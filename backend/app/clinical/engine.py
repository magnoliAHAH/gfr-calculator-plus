"""Клиническое ядро: алгоритм из раздела 4.1.2 ТЗ.

Модуль не знает про БД и HTTP. На вход — список активных правил (RuleData) и CalcInput,
на выход — Recommendation либо исключение FailSafe. Аудит (шаг 8) делает вызывающий слой.
"""
from __future__ import annotations

import math

from app.clinical.failsafe import FailSafe
from app.clinical.formulas import (
    FORMULAS,
    STANDARD_BSA_M2,
    bsa_mosteller,
    compute_renal_function,
)
from app.clinical.types import AKI_ORDER, SUPPORTED_RRT, CalcInput, Recommendation, RuleData
from app.clinical.weights import WeightResult, select_weight

_EPS = 1e-9


def _rebase_renal_value(
    value: float, calc_indexed: bool, inp: CalcInput
) -> tuple[float, float]:
    """Приводит СКФ к единицам диапазонов правила, если выбранная формула их не совпадает.

    Диапазоны в инструкциях заданы по клиренсу креатинина (мл/мин, Cockcroft-Gault). CKD-EPI даёт
    мл/мин/1.73 м², поэтому для сопоставления с диапазонами значение переводится в мл/мин через ППТ
    пациента (Mosteller): eGFR × ППТ / 1.73. В обратную сторону — делением. Нужны рост и ФАКТИЧЕСКИЙ вес.
    Возвращает (значение, ППТ).
    """
    if inp.height_cm is None:
        raise FailSafe(
            "missing_height_for_weight_rule",
            "Для пересчёта СКФ между мл/мин и мл/мин/1.73 м² нужен рост пациента.",
        )
    if inp.weight_kg is None:
        raise FailSafe(
            "missing_weight", "Для пересчёта СКФ между мл/мин и мл/мин/1.73 м² нужен вес пациента."
        )
    bsa = bsa_mosteller(inp.height_cm, inp.weight_kg)
    factor = bsa / STANDARD_BSA_M2
    return (value * factor if calc_indexed else value / factor), bsa


def round_to_step(value: float, step: float) -> float:
    """Округление до ближайшего кратного step (середина — вверх)."""
    if step <= 0:
        return value
    return math.floor(value / step + 0.5 + _EPS) * step


def floor_to_step(value: float, step: float) -> float:
    if step <= 0:
        return value
    return math.floor(value / step + _EPS) * step


def _by_min_crcl(rules: list[RuleData]) -> list[RuleData]:
    return sorted(rules, key=lambda r: r.min_crcl if r.min_crcl is not None else float("-inf"))


def find_bracket(rules: list[RuleData], renal_value: float) -> RuleData | None:
    """Брекет: min_crcl <= value < max_crcl (нижняя граница включительно, верхняя нет)."""
    for rule in _by_min_crcl(rules):
        if rule.min_crcl is None or rule.max_crcl is None:
            continue
        if rule.min_crcl <= renal_value < rule.max_crcl:
            return rule
    return None


def _validate_patient(rule: RuleData, inp: CalcInput) -> None:
    if inp.age_years < rule.min_age_years or inp.age_years > rule.max_age_years:
        raise FailSafe(
            "age_out_of_range",
            f"Возраст {inp.age_years:g} лет вне диапазона {rule.min_age_years}–{rule.max_age_years} "
            "для данного правила.",
        )
    if inp.pregnancy and rule.pregnancy_contraindicated:
        raise FailSafe("pregnancy_contraindicated", "Препарат противопоказан при беременности.")


def calculate(rules: list[RuleData], inp: CalcInput) -> Recommendation:
    """Шаги 1–7 алгоритма. `rules` — все активные правила для (препарат, показание, организация)."""
    # 1. Активные правила
    if not rules:
        raise FailSafe("no_active_rule", "Для препарата и показания нет активного правила.")

    # 6 (часть). Правила нужного RRT-режима
    if inp.rrt_mode not in SUPPORTED_RRT:
        raise FailSafe("rrt_mode_not_supported", f"Неизвестный режим RRT: {inp.rrt_mode}.")
    mode_rules = [r for r in rules if r.rrt_mode == inp.rrt_mode]
    if not mode_rules:
        if inp.rrt_mode == "none":
            raise FailSafe("no_matching_bracket", "Нет правил для пациента без RRT.")
        raise FailSafe(
            "rrt_mode_not_supported",
            f"Для режима RRT «{inp.rrt_mode}» у препарата нет правила.",
        )
    # Формула, правило веса, возрастные и AKI-ограничения общие для группы брекетов:
    # берём их из брекета с наименьшим min_crcl.
    ref = _by_min_crcl(mode_rules)[0]

    # 2. Возраст / беременность. ECMO в ТЗ не имеет fail-safe причины — даёт предупреждение.
    _validate_patient(ref, inp)

    # 5. AKI (проверяем до тяжёлых расчётов — результат всё равно был бы заблокирован).
    # Блок нужен потому, что формулы по креатинину неверны при нестабильной функции почек. При ЗПТ
    # креатинин не используется (брекет выбирается по режиму), поэтому ОПП там не блокирует расчёт:
    # пациенты на ЗПТ с ОПП — как раз целевая группа таких правил.
    if inp.rrt_mode == "none" and AKI_ORDER[inp.aki_stage] > AKI_ORDER[ref.max_allowed_aki]:
        raise FailSafe(
            "severe_aki_requires_consult",
            f"У пациента AKI {inp.aki_stage}, максимально допустимо для правила: "
            f"{ref.max_allowed_aki}. Дозирование требует индивидуального подхода.",
        )

    # Формула правила задаёт единицы диапазонов; врач может выбрать другую формулу «на лету».
    rule_formula = FORMULAS[ref.formula_code]
    calc_code = inp.formula_code or ref.formula_code
    if calc_code not in FORMULAS:
        raise FailSafe("formula_not_supported", f"Неизвестная формула расчёта функции почек: {calc_code}.")
    calc_formula = FORMULAS[calc_code]
    rrt = inp.rrt_mode != "none"
    # При RRT функция почек не считается, поэтому вес нужен только для доз в мг/кг.
    needs_weight = (calc_formula.requires_weight and not rrt) or any(
        r.dose_per_kg is not None for r in mode_rules
    )

    # 3. Вес
    weight: WeightResult | None = None
    if needs_weight:
        weight = select_weight(ref.weight_rule, inp.weight_kg, inp.height_cm, inp.sex_at_birth)

    # 4. Почечная метрика. При RRT не считается: брекет определяется режимом.
    renal_value: float | None = None
    bracket = ref
    converted = False
    extra_warnings: list[str] = []
    if not rrt:
        if inp.creatinine_umol_l is None:
            raise FailSafe("missing_creatinine", "Для расчёта функции почек необходим креатинин.")
        renal_value = compute_renal_function(
            calc_code,
            inp.age_years,
            weight.used_kg if weight else inp.weight_kg,
            inp.creatinine_umol_l,
            inp.sex_at_birth,
        )
        if calc_formula.indexed != rule_formula.indexed:
            renal_value, bsa = _rebase_renal_value(renal_value, calc_formula.indexed, inp)
            converted = True
            extra_warnings.append(
                f"Формула {calc_formula.name}: диапазоны правила заданы в {rule_formula.output_unit}, "
                f"значение пересчитано через площадь поверхности тела {bsa:.2f} м² (Mosteller)."
            )
        elif calc_code != ref.formula_code:
            extra_warnings.append(
                f"Функция почек рассчитана по формуле {calc_formula.name}; "
                f"диапазоны правила составлены для {rule_formula.name}."
            )
        # 6. Брекет
        bracket = find_bracket(mode_rules, renal_value)
        if bracket is None:
            raise FailSafe(
                "no_matching_bracket",
                f"Для значения {renal_value:.1f} {rule_formula.output_unit} нет подходящего диапазона.",
            )

    # 7. Доза
    rec = _build_dose(bracket, weight, renal_value, inp)
    rec.calc_formula_code = calc_code
    rec.basis_converted = converted
    rec.warnings.extend(extra_warnings)
    return rec


def _build_dose(
    rule: RuleData, weight: WeightResult | None, renal_value: float | None, inp: CalcInput
) -> Recommendation:
    step = rule.rounding_step_mg
    warnings: list[str] = []

    if rule.dose_mg is not None:
        raw = rule.dose_mg
    else:
        if weight is None:
            raise FailSafe("missing_weight", "Для расчёта дозы необходим вес пациента.")
        raw = rule.dose_per_kg * weight.used_kg
    dose = round_to_step(raw, step)

    capped = False
    if rule.max_daily_dose_mg is not None:
        doses_per_day = 24 / rule.frequency_hours if rule.frequency_hours else 1
        if dose * doses_per_day > rule.max_daily_dose_mg + _EPS:
            dose = floor_to_step(rule.max_daily_dose_mg / doses_per_day, step)
            capped = True
            warnings.append(
                f"Доза ограничена максимальной суточной дозой {rule.max_daily_dose_mg:g} мг."
            )

    loading = None
    if rule.loading_dose_per_kg is not None and weight is not None:
        loading = round_to_step(rule.loading_dose_per_kg * weight.used_kg, step)
        warnings.append(f"Нагрузочная доза в первые сутки: {loading:g} мг.")

    if rule.tdm_required:
        warnings.append("Требуется контроль концентрации препарата (TDM).")
    if inp.ecmo:
        warnings.append("Пациент на ECMO: фармакокинетика может отличаться, оцените дозу клинически.")
    if inp.rrt_mode != "none":
        warnings.append(f"Доза подобрана для режима RRT: {inp.rrt_mode}.")
    elif inp.aki_stage != "none":
        # Не клиническое правило, а предупреждение: формулы по креатинину рассчитаны на стабильную функцию почек.
        warnings.append(
            f"ОПП ({inp.aki_stage}): креатинин нестабилен, расчётная функция почек может отличаться "
            "от истинной. Оцените динамику и контролируйте концентрацию препарата."
        )
    if rule.clinical_note:
        warnings.append(rule.clinical_note)

    return Recommendation(
        rule=rule,
        weight=weight,
        renal_value=renal_value,
        dose_mg=dose,
        frequency_hours=rule.frequency_hours,
        loading_dose_mg=loading,
        capped=capped,
        warnings=warnings,
    )
