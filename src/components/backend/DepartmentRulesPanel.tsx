import { ListChecks, Save } from 'lucide-react';
import { useEffect, useId, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { DepartmentSettings, Pathway, ReadinessRule } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import type { MessageKey } from '../../i18n';
import { Button, Card, CardHeader, Segmented } from '../layout/primitives';

const PATHWAYS: Pathway[] = ['stroke', 'trauma', 'pulmonary_embolism', 'acute_abdomen', 'referral_urgent', 'referral_semi_urgent'];
const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40';
const same = (a: ReadinessRule, b: ReadinessRule) => a.await_egfr === b.await_egfr && a.hold_until === b.hold_until;

/**
 * What each pathway waits for before a contrast scan (radiologist / administrator). The defaults are this prototype's
 * assumptions and say so until the department saves its own; a change applies to patients registered after it.
 */
export function DepartmentRulesPanel() {
  const be = useBackend();
  const canEdit = be.can('department:settings');
  if (!canEdit) return null;
  return <RulesForm />;
}

function RulesForm() {
  const be = useBackend();
  const toast = useToast();
  const { t } = useT();
  const ids = { iv: useId(), idle: useId(), escalate: useId() };
  const [row, setRow] = useState<DepartmentSettings | null>(null);
  const [rules, setRules] = useState<Record<Pathway, ReadinessRule> | null>(null);
  const [iv, setIv] = useState('');
  const [idle, setIdle] = useState('15');
  const [escalate, setEscalate] = useState('3');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = (s: DepartmentSettings) => {
    setRow(s);
    setRules(s.readiness_rules ?? null);
    setIv(s.iv_request_text ?? '');
    setIdle(String(s.idle_signout_min ?? 15));
    setEscalate(String(s.approval_escalate_min ?? 3));
  };
  useEffect(() => {
    let cancelled = false;
    api.departmentSettings().then((s) => !cancelled && load(s), (e) => !cancelled && setErr(e instanceof ApiError ? e.message : String(e)));
    return () => {
      cancelled = true;
    };
  }, []);

  const save = async () => {
    if (!row || !rules) return;
    const minutes = Number(idle);
    if (!Number.isInteger(minutes) || minutes < 5 || minutes > 120) return setErr(t('rules.idleRange'));
    const escalateMin = Number(escalate);
    if (!Number.isInteger(escalateMin) || escalateMin < 1 || escalateMin > 30) return setErr(t('rules.escalateRange'));
    const changed = Object.fromEntries(PATHWAYS.filter((p) => !row.readiness_rules || !same(rules[p], row.readiness_rules[p])).map((p) => [p, rules[p]]));
    const body: Parameters<typeof api.updateDepartmentSettings>[0] = { expected_version: row.row_version };
    if (Object.keys(changed).length) body.readiness_rules = changed;
    // Saving unchanged example defaults confirms them: they become the department's own rules.
    else if (!row.readiness_rules_confirmed) body.readiness_rules = rules;
    if (iv.trim() !== (row.iv_request_text ?? '')) body.iv_request_text = iv.trim();
    if (minutes !== (row.idle_signout_min ?? 15)) body.idle_signout_min = minutes;
    if (escalateMin !== (row.approval_escalate_min ?? 3)) body.approval_escalate_min = escalateMin;
    setBusy(true);
    setErr(null);
    try {
      const out = await api.updateDepartmentSettings(body);
      load(out);
      toast.push({ tone: 'success', title: t('rules.saved') });
      await be.refresh();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const set = (p: Pathway, patch: Partial<ReadinessRule>) => rules && setRules({ ...rules, [p]: { ...rules[p], ...patch } });

  return (
    <Card className="p-5" aria-label={t('rules.title')}>
      <CardHeader icon={ListChecks} tone="primary" title={t('rules.title')} subtitle={t('rules.subtitle')} />
      {row && (
        <p className={`mt-3 rounded-lg px-3 py-2 text-[12.5px] font-medium ${row.readiness_rules_confirmed ? 'bg-canvas text-ink-2' : 'bg-amber-50 text-amber-900 ring-1 ring-inset ring-amber-600/15'}`}>
          {row.readiness_rules_confirmed ? t('rules.confirmed', { version: row.row_version }) : t('rules.unconfirmed')}
        </p>
      )}
      {rules && (
        <div className="mt-3 divide-y divide-black/[0.06]">
          {PATHWAYS.map((p) => (
            <fieldset key={p} className="grid gap-2 py-2.5 sm:grid-cols-[minmax(9rem,1fr)_auto_auto] sm:items-center sm:gap-4">
              <legend className="float-left text-[13px] font-semibold text-ink">{t(`path.${p}` as MessageKey)}</legend>
              <div className="clear-left sm:clear-none">
                <span className="block text-[11px] text-muted" aria-hidden>
                  {t('rules.awaitEgfr')}
                </span>
                <Segmented
                  size="sm"
                  label={t('rules.awaitEgfr')}
                  value={rules[p].await_egfr ? 'wait' : 'no'}
                  onChange={(v) => set(p, { await_egfr: v === 'wait' })}
                  options={[
                    { value: 'wait', label: t('rules.waits') },
                    { value: 'no', label: t('rules.noWait') },
                  ]}
                />
              </div>
              <div>
                <span className="block text-[11px] text-muted" aria-hidden>
                  {t('rules.holdUntil')}
                </span>
                <Segmented
                  size="sm"
                  label={t('rules.holdUntil')}
                  value={rules[p].hold_until}
                  onChange={(v) => set(p, { hold_until: v })}
                  options={[
                    { value: 'reported', label: t('rules.reported') },
                    { value: 'checked', label: t('rules.checked') },
                  ]}
                />
              </div>
            </fieldset>
          ))}
        </div>
      )}
      <div className="mt-3 grid gap-3 sm:grid-cols-[1fr_auto]">
        <div>
          <label htmlFor={ids.iv} className="text-[11.5px] font-medium text-ink">
            {t('rules.ivText')}
          </label>
          <input id={ids.iv} className={field} maxLength={120} value={iv} placeholder={t('rules.ivPlaceholder')} disabled={busy || !row} onChange={(e) => setIv(e.target.value)} />
        </div>
        <div>
          <label htmlFor={ids.idle} className="text-[11.5px] font-medium text-ink">
            {t('rules.idle')}
          </label>
          <input id={ids.idle} type="number" min={5} max={120} className={field} value={idle} disabled={busy || !row} onChange={(e) => setIdle(e.target.value)} />
        </div>
      </div>
      <div className="mt-3 max-w-md">
        <label htmlFor={ids.escalate} className="text-[11.5px] font-medium text-ink">
          {t('rules.escalate')}
        </label>
        <input id={ids.escalate} type="number" min={1} max={30} className={field} value={escalate} disabled={busy || !row} onChange={(e) => setEscalate(e.target.value)} />
      </div>
      <p className="mt-3 text-[11.5px] text-muted">{t('rules.newOnly')}</p>
      <p className="mt-1 text-[11.5px] text-muted">{t('rules.noJudgement')}</p>
      <div className="mt-3 flex justify-end">
        <Button size="sm" variant="primary" icon={Save} onClick={() => void save()} disabled={busy || !row}>
          {t('rules.save')}
        </Button>
      </div>
      {err && (
        <p role="alert" className="mt-2 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </Card>
  );
}
