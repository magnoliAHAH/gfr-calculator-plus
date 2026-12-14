"""Клиническое ядро: округление, брекеты, demo-сценарии ТЗ 4.7, колистин, max daily dose."""
import pytest

from app.clinical.engine import calculate, find_bracket, floor_to_step, round_to_step
from app.clinical.failsafe import FailSafe
from app.clinical.formulas import ckd_epi_2021, cockcroft_gault, deindex_gfr
from app.clinical.types import CalcInput
from tests.unit.conftest import rules_for


def inp(**kw) -> CalcInput:
    base = dict(age_years=50, sex_at_birth="male", weight_kg=80, height_cm=175, creatinine_umol_l=88.4)
    base.update(kw)
    return CalcInput(**base)


# ---------- округление ----------

@pytest.mark.parametrize(
    "value,step,expected",
    [(1352.8, 50, 1350), (1375, 50, 1400), (1374.9, 50, 1350), (1050, 50, 1050),
     (100, 250, 0), (125, 250, 250), (1352.8, 0, 1352.8)],
)
def test_round_to_step(value, step, expected):
    assert round_to_step(value, step) == pytest.approx(expected)


def test_floor_to_step():
    assert floor_to_step(1000, 50) == 1000
    assert floor_to_step(1049.9, 50) == 1000
    assert floor_to_step(0.3 * 3 * 1000, 50) == 900  # защита от float-ошибок


# ---------- брекеты ----------

def test_bracket_lower_inclusive_upper_exclusive(vanco):
    assert find_bracket(vanco, 50).min_crcl == 50      # 50 -> верхний брекет
    assert find_bracket(vanco, 49.999).min_crcl == 30
    assert find_bracket(vanco, 30).min_crcl == 30
    assert find_bracket(vanco, 15).min_crcl == 15
    assert find_bracket(vanco, 14.99).min_crcl == 0
    assert find_bracket(vanco, 0).min_crcl == 0


def test_bracket_none_when_out_of_range(vanco):
    assert find_bracket(vanco, -1) is None
    assert find_bracket(vanco, 999) is None  # верхняя граница исключена


@pytest.mark.parametrize(
    "scr_mgdl,expected_freq",
    [(0.5, 12), (1.3, 12), (2.0, 24), (3.5, 48), (8.0, None)],
)
def test_vanco_frequency_by_renal_function(vanco, scr_mgdl, expected_freq):
    rec = calculate(vanco, inp(creatinine_umol_l=scr_mgdl * 88.4, weight_kg=70, height_cm=None))
    assert rec.frequency_hours == expected_freq


def test_single_dose_has_no_frequency(vanco):
    rec = calculate(vanco, inp(creatinine_umol_l=900, weight_kg=70, height_cm=None))
    d = rec.to_dict()["dose"]
    assert d["frequency_hours"] is None and d["single_dose"] is True


# ---------- demo-сценарии (ТЗ 4.7) ----------

def test_demo1_obesity_vanco_abw(vanco):
    # 45 лет, М, 120 кг, 175 см (BMI 39.2); Cr подобран так, чтобы CrCl ~95
    rec = calculate(vanco, inp(age_years=45, weight_kg=120, height_cm=175, creatinine_umol_l=110.7))
    d = rec.to_dict()
    assert d["weight"]["type"] == "ABW"
    assert d["weight"]["used_kg"] == pytest.approx(90.28, abs=0.01)
    assert d["weight"]["bmi"] == pytest.approx(39.2, abs=0.05)
    assert d["renal_function"]["value"] == pytest.approx(95.0, abs=0.6)
    assert d["dose"]["amount_mg"] == 1350
    assert d["dose"]["frequency_hours"] == 12
    assert d["tdm_required"] is True


def test_demo3_amikacin_renal_adjustment(amikacin):
    # 65 лет, М, 70 кг, CrCl ~25 (Cr 257.9)
    rec = calculate(amikacin, inp(age_years=65, weight_kg=70, height_cm=None, creatinine_umol_l=257.9))
    d = rec.to_dict()
    assert d["renal_function"]["value"] == pytest.approx(25.0, abs=0.2)
    assert d["dose"]["amount_mg"] == 1050
    assert d["dose"]["frequency_hours"] == 48


# ---------- колистин ----------

def test_colistin_uses_strict_ibw(colistin):
    rec = calculate(colistin, inp(weight_kg=120, height_cm=175, creatinine_umol_l=60))
    assert rec.weight.type == "IBW"
    assert rec.dose_mg == pytest.approx(2.5 * 70.47, abs=5)


def test_colistin_loading_dose_bracket(colistin):
    # CG: 40 лет, IBW 70.47, Cr 1.5 mg/dl -> 100*70.47/(72*1.5) = 65.2 -> брекет 50–80
    rec = calculate(colistin, inp(age_years=40, weight_kg=80, height_cm=175, creatinine_umol_l=1.5 * 88.4))
    assert rec.loading_dose_mg is not None
    assert rec.loading_dose_mg > rec.dose_mg
    assert any("Нагрузочная" in w for w in rec.warnings)


# ---------- max daily dose ----------

def test_max_daily_dose_caps_dose():
    rules = rules_for("VANCO_IV", max_daily_dose_mg=2000.0)
    rec = calculate(rules, inp(age_years=45, weight_kg=120, height_cm=175, creatinine_umol_l=110.7))
    assert rec.dose_mg == 1000  # 2000 мг/сут / 2 приёма
    assert rec.capped is True
    assert rec.to_dict()["dose"]["capped_by_max_daily"] is True


def test_max_daily_not_applied_when_below():
    rules = rules_for("VANCO_IV", max_daily_dose_mg=5000.0)
    rec = calculate(rules, inp(age_years=45, weight_kg=120, height_cm=175, creatinine_umol_l=110.7))
    assert rec.dose_mg == 1350 and rec.capped is False


# ---------- выбор формулы СКФ «на лету» ----------

def test_default_formula_is_the_rule_formula(vanco):
    rec = calculate(vanco, inp(age_years=45, weight_kg=120, height_cm=175, creatinine_umol_l=110.7))
    d = rec.to_dict()
    assert d["formula"]["code"] == "cockcroft_gault" and d["renal_function"]["unit"] == "mL/min"


def test_ckd_epi_is_rebased_to_ml_min_via_bsa_to_hit_cg_brackets(vanco):
    # 45 лет, М, 120 кг, 175 см, Cr 110.7: CKD-EPI ~ 78 мл/мин/1.73 м²; ППТ = sqrt(175*120/3600) = 2.415 м²
    # -> абсолютная СКФ ~ 109 мл/мин (а не 78): тот же верхний диапазон (>= 50), доза не меняется.
    inp_ = inp(age_years=45, weight_kg=120, height_cm=175, creatinine_umol_l=110.7, formula_code="ckd_epi_2021")
    rec = calculate(vanco, inp_)
    d = rec.to_dict()
    egfr = ckd_epi_2021(45, 110.7, "male")
    assert d["renal_function"]["value"] == pytest.approx(deindex_gfr(egfr, 175, 120), abs=0.1)
    assert d["renal_function"]["unit"] == "mL/min"          # единицы правила, а не формулы
    assert d["formula"]["code"] == "ckd_epi_2021" and "ППТ" in d["formula"]["name"]
    assert any("площадь поверхности" in w for w in rec.warnings)
    assert d["dose"]["amount_mg"] == 1350


def test_formula_choice_can_move_patient_to_another_bracket(vanco):
    # Пожилая худая пациентка: CG занижает клиренс сильнее, чем CKD-EPI с пересчётом на малую ППТ
    base = dict(age_years=80, sex_at_birth="female", weight_kg=50, height_cm=155, creatinine_umol_l=100)
    cg = calculate(vanco, inp(**base)).to_dict()["renal_function"]["value"]
    epi = calculate(vanco, inp(**base, formula_code="ckd_epi_2021")).to_dict()["renal_function"]["value"]
    assert cg != pytest.approx(epi, abs=1.0)  # формулы реально дают разные значения


def test_ckd_epi_requires_height_and_weight_for_rebase(vanco):
    with pytest.raises(FailSafe) as e:
        calculate(vanco, inp(formula_code="ckd_epi_2021", height_cm=None))
    assert e.value.reason == "missing_height_for_weight_rule"
    with pytest.raises(FailSafe) as e:
        calculate(vanco, inp(formula_code="ckd_epi_2021", weight_kg=None))
    assert e.value.reason == "missing_weight"


def test_unknown_formula_is_failsafe(vanco):
    with pytest.raises(FailSafe) as e:
        calculate(vanco, inp(formula_code="magic"))
    assert e.value.reason == "formula_not_supported"


def test_cockcroft_gault_on_ckd_epi_rule_is_converted_back():
    # Правило в мл/мин/1.73 м² (CKD-EPI), а врач выбрал Cockcroft-Gault (мл/мин): пересчёт в обратную сторону
    import dataclasses
    rule = dataclasses.replace(rules_for("VANCO_IV")[0], formula_code="ckd_epi_2021", dose_per_kg=None,
                               dose_mg=500.0, min_crcl=0, max_crcl=500)
    rec = calculate([rule], inp(formula_code="cockcroft_gault"))
    d = rec.to_dict()
    assert d["renal_function"]["unit"] == "mL/min/1.73m2"
    assert d["renal_function"]["value"] < cockcroft_gault(50, 80, 88.4, "male")  # ППТ 1.97 > 1.73 -> делим


def test_aki_adds_unstable_creatinine_warning_when_allowed(vanco):
    rec = calculate(vanco, inp(aki_stage="stage_1"))
    assert any("ОПП" in w and "нестабилен" in w for w in rec.warnings)


def test_rrt_hd_rules_for_all_three_drugs_have_sources(vanco, amikacin, colistin):
    for rules, mode in ((vanco, "hd"), (amikacin, "hd"), (colistin, "hd")):
        rec = calculate(rules, inp(rrt_mode=mode, creatinine_umol_l=None, aki_stage="stage_3"))
        f = rec.to_dict()["formula"]
        assert f["source_url"].startswith("http") and "Инструкция" in f["source"]
        assert rec.to_dict()["tdm_required"] is True

