import { describe, expect, it } from 'vitest';
import { bracketsOverlap, toRuleSpec, BLANK_RULE } from '@/components/admin/ruleForm';
import { rangeError, toDemoRequest, toRequest, valuesFromScenario, EMPTY_VALUES } from '@/components/calc/formValues';
import { t, tDynamic } from '@/i18n';
import ru from '@/i18n/ru.json';
import { formatNumber, toOptionalNumber } from '@/lib/utils';

describe('toOptionalNumber', () => {
  it('maps empty to undefined and keeps zero', () => {
    expect(toOptionalNumber('')).toBeUndefined();
    expect(toOptionalNumber('0')).toBe(0);
    expect(toOptionalNumber('12.5')).toBe(12.5);
    expect(Number.isNaN(toOptionalNumber('abc'))).toBe(true);
  });
});

describe('rangeError (ТЗ 4.1.1)', () => {
  it('requires age but not weight', () => {
    expect(rangeError('age_years', '', true)).toBe('required');
    expect(rangeError('weight_kg', '', false)).toBeUndefined();
  });
  it('checks inclusive boundaries', () => {
    expect(rangeError('weight_kg', '20', false)).toBeUndefined();
    expect(rangeError('weight_kg', '19.9', false)).toBe('range');
    expect(rangeError('weight_kg', '400', false)).toBeUndefined();
    expect(rangeError('weight_kg', '401', false)).toBe('range');
    expect(rangeError('height_cm', '99', false)).toBe('range');
    expect(rangeError('creatinine_umol_l', '10', false)).toBeUndefined();
    expect(rangeError('creatinine_umol_l', '3001', false)).toBe('range');
    expect(rangeError('age_years', '0', true)).toBeUndefined();
    expect(rangeError('age_years', '121', true)).toBe('range');
  });
  it('rejects non-numeric input', () => {
    expect(rangeError('age_years', 'abc', true)).toBe('range');
  });
});

describe('request mapping', () => {
  const filled = {
    ...EMPTY_VALUES, drug_code: 'VANCO_IV', indication: 'sepsis_bacteremia', age_years: '45',
    sex_at_birth: 'male' as const, weight_kg: '120', creatinine_umol_l: '', patient_ref: '  p_1  ',
  };
  it('sends nulls for empty optional fields and trims patient_ref', () => {
    const r = toRequest(filled);
    expect(r.age_years).toBe(45);
    expect(r.weight_kg).toBe(120);
    expect(r.height_cm).toBeNull();
    expect(r.creatinine_umol_l).toBeNull();
    expect(r.patient_ref).toBe('p_1');
  });
  it('demo request has no patient_ref', () => {
    expect('patient_ref' in toDemoRequest(filled)).toBe(false);
  });
  it('round-trips a demo scenario into form values', () => {
    const v = valuesFromScenario({
      drug_code: 'AMIKACIN_IV', indication: 'sepsis_bacteremia', age_years: 65, sex_at_birth: 'male',
      weight_kg: 70, creatinine_umol_l: 257.9, aki_stage: 'none', rrt_mode: 'none', pregnancy: false, ecmo: false,
    });
    expect(v.weight_kg).toBe('70');
    expect(v.height_cm).toBe('');
    expect(v.creatinine_umol_l).toBe('257.9');
  });
});

describe('bracketsOverlap', () => {
  const b = (min: string, max: string) => ({
    min_crcl: min, max_crcl: max, dose_per_kg: '', dose_mg: '', frequency_hours: '', tdm_required: false,
  });
  it('detects overlap', () => expect(bracketsOverlap([b('0', '60'), b('50', '100')])).toBe(true));
  it('allows touching ranges (upper bound exclusive)', () =>
    expect(bracketsOverlap([b('50', '100'), b('0', '50')])).toBe(false));
  it('ignores incomplete rows', () => expect(bracketsOverlap([b('0', '50'), b('', '')])).toBe(false));
});

describe('toRuleSpec', () => {
  it('maps blanks to null and fills server defaults', () => {
    const spec = toRuleSpec({
      ...BLANK_RULE, indication: ' x ', source: ' S ',
      brackets: [{ min_crcl: '0', max_crcl: '50', dose_per_kg: '15', dose_mg: '', frequency_hours: '', tdm_required: true }],
    });
    expect(spec.indication).toBe('x');
    expect(spec.source).toBe('S');
    expect(spec.brackets[0]).toMatchObject({ dose_per_kg: 15, dose_mg: null, frequency_hours: null, tdm_required: true });
    expect(spec.min_age_years).toBe(18);
  });
});

describe('i18n', () => {
  it('substitutes params and leaves unknown ones visible', () => {
    expect(t('result.dose.every', { amount: '1350 мг', hours: 12 })).toBe('1350 мг каждые 12 ч');
    expect(t('validation.range', { min: 1 })).toBe('Допустимо от 1 до {max}');
  });
  it('falls back to the raw code when there is no translation', () => {
    expect(tDynamic('role', 'physician')).toBe('Врач');
    expect(tDynamic('role', 'martian')).toBe('martian');
    expect(tDynamic('role', null)).toBe('—');
  });
  it('has a translation for every fail-safe reason from the TZ', () => {
    for (const code of [
      'age_out_of_range', 'pregnancy_contraindicated', 'missing_height_for_weight_rule', 'missing_creatinine',
      'severe_aki_requires_consult', 'no_matching_bracket', 'rrt_mode_not_supported', 'no_active_rule',
    ]) expect(ru).toHaveProperty(`failsafe.${code}`);
  });
  it('has every override reason and decision status', () => {
    for (const c of ['clinical_judgment', 'palliative', 'dialysis_schedule', 'pk_data', 'mdr_pathogen', 'other'])
      expect(ru).toHaveProperty(`override.${c}`);
    for (const d of ['pending', 'accepted', 'overridden', 'contraindication_acknowledged'])
      expect(ru).toHaveProperty(`decision.${d}`);
  });
});

describe('formatNumber', () => {
  it('handles null and rounding', () => {
    expect(formatNumber(null)).toBe('—');
    expect(formatNumber(95.24)).toMatch(/95[.,]2/);
  });
});
