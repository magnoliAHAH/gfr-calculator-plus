"""Правила для ЗПТ (HD/PD/CVVH/CVVHDF) со ссылками на инструкции ГРЛС + колонка source_url.

Что делает:
  * dosage_rules.source_url — ссылка на источник правила (карточка ГРЛС);
  * для каждой организации, где у ванкомицина/амикацина/колистина есть активные правила без ЗПТ,
    создаёт НОВУЮ версию показания: копия действующих диапазонов (в т.ч. изменённых организацией) +
    строки ЗПТ из app.seed_data. Прежняя версия закрывается (retired_at), история аудита не затрагивается.

Идемпотентна: показания, у которых ЗПТ-строки уже есть, пропускаются.
Откат (downgrade) удаляет только колонку: dosage_rules append-only, версии правил не удаляются.
Данные ЗПТ берутся из app.seed_data (единый источник для seed и миграции).
"""
from alembic import op
from sqlalchemy import text

from app.seed_data import RULES

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_COPY_COLS = (
    "organization_id, drug_id, indication, formula_code, weight_rule, rrt_mode, min_crcl, max_crcl, "
    "max_allowed_aki, min_age_years, max_age_years, pregnancy_contraindicated, dose_mg, dose_per_kg, "
    "loading_dose_per_kg, frequency_hours, infusion_duration_min, max_daily_dose_mg, tdm_required, "
    "clinical_note, source, source_url, created_by"
)

_INSERT_RRT = text(
    "INSERT INTO dosage_rules (organization_id, drug_id, version, indication, formula_code, weight_rule, "
    "rrt_mode, max_allowed_aki, min_age_years, max_age_years, pregnancy_contraindicated, dose_mg, "
    "dose_per_kg, frequency_hours, tdm_required, clinical_note, source, source_url) "
    "VALUES (:o, :d, :v, :indication, :formula_code, :weight_rule, :rrt_mode, :max_allowed_aki, "
    ":min_age_years, :max_age_years, :pregnancy_contraindicated, :dose_mg, :dose_per_kg, "
    ":frequency_hours, :tdm_required, :clinical_note, :source, :source_url)"
)


def upgrade() -> None:
    op.execute("ALTER TABLE dosage_rules ADD COLUMN source_url TEXT")
    conn = op.get_bind()

    rrt_rows = [r for r in RULES if r["rrt_mode"] != "none"]
    targets = sorted({(r["drug_code"], r["indication"]) for r in rrt_rows})
    for drug_code, indication in targets:
        rows = [r for r in rrt_rows if r["drug_code"] == drug_code and r["indication"] == indication]
        # Показания с активными правилами без ЗПТ-строк (повторный запуск ничего не найдёт)
        found = conn.execute(
            text(
                "SELECT d.organization_id, d.id FROM drugs d "
                "JOIN dosage_rules r ON r.drug_id = d.id AND r.organization_id = d.organization_id "
                "WHERE d.drug_code = :c AND r.indication = :i AND r.retired_at IS NULL "
                "GROUP BY d.organization_id, d.id HAVING bool_and(r.rrt_mode = 'none')"
            ),
            {"c": drug_code, "i": indication},
        ).all()
        for org_id, drug_id in found:
            key = {"o": org_id, "d": drug_id, "i": indication}
            version = conn.execute(
                text("SELECT max(version) + 1 FROM dosage_rules "
                     "WHERE drug_id = :d AND indication = :i AND organization_id = :o"), key
            ).scalar_one()
            old_ids = [x[0] for x in conn.execute(
                text("SELECT id FROM dosage_rules WHERE drug_id = :d AND indication = :i "
                     "AND organization_id = :o AND retired_at IS NULL"), key)]
            # Общие параметры версии (формула, вес, AKI, возраст, беременность) — из действующих правил организации
            ref = conn.execute(
                text("SELECT formula_code, weight_rule, max_allowed_aki, min_age_years, max_age_years, "
                     "pregnancy_contraindicated FROM dosage_rules WHERE id = ANY(CAST(:ids AS int[])) "
                     "ORDER BY min_crcl NULLS FIRST LIMIT 1"), {"ids": old_ids}
            ).mappings().one()
            conn.execute(
                text(f"INSERT INTO dosage_rules ({_COPY_COLS}, version) "
                     f"SELECT {_COPY_COLS}, CAST(:v AS int) FROM dosage_rules "
                     "WHERE id = ANY(CAST(:ids AS int[]))"),
                {"v": version, "ids": old_ids},
            )
            for r in rows:
                conn.execute(_INSERT_RRT, {
                    "o": org_id, "d": drug_id, "v": version, "indication": indication,
                    "rrt_mode": r["rrt_mode"], "dose_mg": r.get("dose_mg"), "dose_per_kg": r.get("dose_per_kg"),
                    "frequency_hours": r["frequency_hours"], "tdm_required": r["tdm_required"],
                    "clinical_note": r.get("clinical_note"), "source": r["source"],
                    "source_url": r.get("source_url"),
                    # формула, правило веса, AKI, возраст и беременность — как у действующих правил организации
                    **ref,
                })
            conn.execute(text("UPDATE dosage_rules SET retired_at = now() WHERE id = ANY(CAST(:ids AS int[]))"),
                         {"ids": old_ids})


def downgrade() -> None:
    # dosage_rules append-only: созданные версии не удаляются, убирается только колонка со ссылками.
    op.execute("ALTER TABLE dosage_rules DROP COLUMN IF EXISTS source_url")
