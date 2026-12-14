import { toast } from 'sonner';
import { ApiProblem } from '@/api/client';
import { t } from '@/i18n';

function titleFor(err: ApiProblem): string {
  if (err.status === 403) return t('error.forbidden');
  if (err.status === 404) return t('error.notfound');
  if (err.status === 409) return t('error.conflict');
  if (err.status === 400) return t('error.validation');
  if (err.status >= 500) return t('error.server');
  return t('error.unexpected');
}

/**
 * Тост ошибки API с correlation_id (ТЗ 7.9). Заголовок — по-русски по коду статуса,
 * техническая деталь сервера и correlation_id — в описании (для обращения в поддержку).
 * Fail-safe сюда не попадает: это штатный исход, а не ошибка.
 */
export function notifyError(err: unknown): void {
  if (err instanceof ApiProblem) {
    const parts = [err.message];
    if (err.correlationId) parts.push(t('error.correlation', { id: err.correlationId }));
    toast.error(titleFor(err), { description: parts.filter(Boolean).join(' · ') });
    return;
  }
  toast.error(t('error.unexpected'));
}

export function notifySuccess(message: string): void {
  toast.success(message);
}

/** Раскладывает ошибки валидации сервера по полям формы (подсветка полей, ТЗ 7.2). */
export function fieldErrorsOf(err: unknown): Record<string, string> {
  if (!(err instanceof ApiProblem)) return {};
  return Object.fromEntries(err.fieldErrors.map((e) => [e.field, e.message]));
}
