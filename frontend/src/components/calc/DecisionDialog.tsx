import { useMutation } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { api, ApiProblem, unwrap, type Schemas } from '@/api/client';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent } from '@/components/ui/dialog';
import { t, type I18nKey } from '@/i18n';
import { notifyError, notifySuccess } from '@/lib/notify';
import { OverrideFields, type DecisionFormValues, type DecisionKind } from './OverrideFields';

interface Props {
  /** Выбранное решение: его определяет кнопка, с которой открыт диалог (принять / переопределить / отклонить). */
  decision: DecisionKind;
  onClose: () => void;
  auditId: number;
  onSaved: () => void;
}

const TITLE_KEYS: Record<DecisionKind, I18nKey> = {
  accepted: 'decision.opt.accepted',
  overridden: 'decision.opt.overridden',
  contraindication_acknowledged: 'decision.opt.contra',
};

function toBody(v: DecisionFormValues): Schemas['DecisionRequest'] {
  const body: Schemas['DecisionRequest'] = { decision: v.decision };
  if (v.decision === 'overridden') {
    body.override_reason_category = v.override_reason_category;
    body.override_reason_text = v.override_reason_text.trim();
    if (v.new_dose_mg !== '') body.new_dose_mg = Number(v.new_dose_mg);
    if (v.new_frequency_hours !== '') body.new_frequency_hours = Number(v.new_frequency_hours);
  } else if (v.decision === 'contraindication_acknowledged') {
    body.override_reason_text = v.override_reason_text.trim();
  }
  return body;
}

export function DecisionDialog({ decision, onClose, auditId, onSaved }: Props) {
  const {
    register, handleSubmit, formState: { errors },
  } = useForm<DecisionFormValues>({
    defaultValues: {
      decision, override_reason_category: '',
      override_reason_text: '', new_dose_mg: '', new_frequency_hours: '',
    },
  });

  const save = useMutation({
    mutationFn: (v: DecisionFormValues) =>
      unwrap(api.POST('/audit/{audit_id}/decision', {
        params: { path: { audit_id: auditId } }, body: toBody(v),
      })),
    onSuccess: () => {
      notifySuccess(t('decision.saved'));
      onClose();
      onSaved();
    },
    onError: (err) => {
      notifyError(err);
      // 409: решение уже есть (например, принято в другой вкладке) — закрываем окно, родитель обновит статус
      if (err instanceof ApiProblem && err.status === 409) {
        onClose();
        onSaved();
      }
    },
  });

  return (
    <Dialog open onOpenChange={(next) => { if (!next) onClose(); }}>
      <DialogContent title={t(TITLE_KEYS[decision])} description={t('decision.description')}>
        <form onSubmit={handleSubmit((v) => save.mutate(v))} className="space-y-4" noValidate>
          <OverrideFields decision={decision} register={register} errors={errors} />

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={onClose}>{t('common.cancel')}</Button>
            <Button type="submit" disabled={save.isPending}>{t('decision.save')}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
