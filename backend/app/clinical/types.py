"""Структуры данных клинического ядра (без зависимости от ORM)."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.clinical.formulas import FORMULAS, interpret_renal_function
from app.clinical.weights import WeightResult

AKI_ORDER = {"none": 0, "stage_1": 1, "stage_2": 2, "stage_3": 3}
SUPPORTED_RRT = ("none", "hd", "pd", "cvvh", "cvvhd", "cvvhdf")


@dataclass(frozen=True)
class RuleData:
    """Строка dosage_rules + параметры препарата, нужные для расчёта."""

    id: int
    version: int
    formula_code: str
    weight_rule: str
    source: str
    rrt_mode: str = "none"
    min_crcl: float | None = None
    max_crcl: float | None = None
    max_allowed_aki: str = "stage_1"
    dose_mg: float | None = None
    dose_per_kg: float | None = None
    loading_dose_per_kg: float | None = None
    frequency_hours: int | None = None
    infusion_duration_min: int | None = 60
    max_daily_dose_mg: float | None = None
    tdm_required: bool = False
    clinical_note: str | None = None
    min_age_years: int = 18
    max_age_years: int = 120
    pregnancy_contraindicated: bool = False
    rounding_step_mg: float = 250.0
    source_url: str | None = None


@dataclass(frozen=True)
class CalcInput:
    age_years: float
    sex_at_birth: str
    aki_stage: str = "none"
    rrt_mode: str = "none"
    pregnancy: bool = False
    ecmo: bool = False
    weight_kg: float | None = None
    height_cm: float | None = None
    creatinine_umol_l: float | None = None
    # Формула расчёта функции почек, выбранная врачом. None — по умолчанию (см. engine.DEFAULT_FORMULA).
    formula_code: str | None = None


def _r(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


@dataclass
class Recommendation:
    rule: RuleData
    weight: WeightResult | None
    renal_value: float | None
    dose_mg: float
    frequency_hours: int | None
    loading_dose_mg: float | None
    capped: bool
    warnings: list[str] = field(default_factory=list)
    # Формула, по которой реально посчитана функция почек (None — как в правиле).
    calc_formula_code: str | None = None
    # Значение пересчитано между мл/мин и мл/мин/1.73 м² через ППТ пациента, чтобы попасть в диапазоны правила.
    basis_converted: bool = False

    def to_dict(self) -> dict:
        r = self.rule
        formula = FORMULAS[self.calc_formula_code or r.formula_code]
        # Значение всегда приведено к единицам правила, поэтому единица — из формулы правила.
        unit = FORMULAS[r.formula_code].output_unit
        name = f"{formula.name} (пересчёт на ППТ)" if self.basis_converted else formula.name
        w = self.weight
        return {
            "formula": {"code": formula.code, "name": name, "source": r.source,
                        "source_url": r.source_url},
            "weight": None
            if w is None
            else {
                "used_kg": _r(w.used_kg, 2),
                "type": w.type,
                "tbw_kg": _r(w.tbw_kg, 2),
                "ibw_kg": _r(w.ibw_kg, 2),
                "bmi": _r(w.bmi, 1),
            },
            "renal_function": None
            if self.renal_value is None
            else {
                "value": round(self.renal_value, 1),
                "unit": unit,
                "interpretation": interpret_renal_function(self.renal_value),
            },
            "dose": {
                "amount_mg": self.dose_mg,
                "frequency_hours": self.frequency_hours,
                "single_dose": self.frequency_hours is None,
                "infusion_duration_min": r.infusion_duration_min,
                "max_daily_dose_mg": r.max_daily_dose_mg,
                "loading_dose_mg": self.loading_dose_mg,
                "capped_by_max_daily": self.capped,
            },
            "tdm_required": r.tdm_required,
            "warnings": self.warnings,
            "rule_version": r.version,
            "rule_id": r.id,
        }
