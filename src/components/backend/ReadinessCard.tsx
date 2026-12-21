import { AlertTriangle, Check, Circle, CircleDashed, Dot } from 'lucide-react';
import { useId, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { CaseFact, CaseView, Channel, FactKey, FactValue } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useT } from '../../i18n';
import { Button, Segmented } from '../layout/primitives';
import { channelLabel, factLabel, hhmm, valueText } from './caseFormat';

const CHANNELS: Channel[] = ['phone', 'line', 'radio', 'paper', 'patient', 'crew', 'ed', 'moph_refer'];
const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40';
const lbl = 'text-[11.5px] font-medium text-ink';

/** State chips: an icon and words, never colour alone. */
function Chip({ state }: { state: CaseFact['state'] }) {
  const { t } = useT();
  const look = {
    reported: { icon: Dot, cls: 'bg-amber-50 text-amber-900 ring-1 ring-inset ring-amber-600/20' },
    checked: { icon: Check, cls: 'bg-emerald-50 text-emerald-800 ring-1 ring-inset ring-emerald-600/20' },
    not_known: { icon: Circle, cls: 'bg-black/[0.04] text-ink-2 ring-1 ring-inset ring-black/10' },
    not_awaited: { icon: CircleDashed, cls: 'border border-dashed border-black/25 bg-white text-ink-2' },
    differs: { icon: AlertTriangle, cls: 'bg-red-50 text-red-800 ring-1 ring-inset ring-red-600/20' },
  }[state];
  const Icon = look.icon;
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11.5px] font-medium ${look.cls}`}>
      <Icon className="h-3.5 w-3.5" aria-hidden />
      {t(`chip.${state}`)}
    </span>
  );
}

type Draft = { tri: 'yes' | 'no' | 'unknown'; num: string; date: string; text: string; none: boolean };
const blank: Draft = { tri: 'unknown', num: '', date: '', text: '', none: false };

function toValue(key: FactKey, d: Draft): FactValue | null {
  if (key === 'prev_contrast_reaction' || key === 'kidney_risk') return d.tri;
  if (key === 'egfr') return d.num.trim() === '' || !Number.isFinite(Number(d.num)) ? null : { value: Number(d.num), test_date: d.date.trim() || null };
  if (key === 'weight') return d.num.trim() === '' || !(Number(d.num) > 0) ? null : { kg: Number(d.num) };
  if (key === 'iv_line') return d.text.trim() ? { text: d.text.trim() } : null;
  return d.none ? { none: true } : d.text.trim() ? { text: d.text.trim() } : null;
}

/** Enter one item: what was reported (with how and when), or the value in the original document when it differs. */
function FactForm({ fact, mode, busy, onCancel, onSubmit }: { fact: CaseFact; mode: 'report' | 'differs'; busy: boolean; onCancel: () => void; onSubmit: (value: FactValue, channel: Channel, note: string, happened: string) => void }) {
  const { t } = useT();
  const ids = { a: useId(), b: useId(), c: useId(), d: useId(), e: useId() };
  const [d, setD] = useState<Draft>(blank);
  const [channel, setChannel] = useState<Channel>('phone');
  const [note, setNote] = useState('');
  const [happened, setHappened] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const k = fact.key;
  const submit = () => {
    const v = toValue(k, d);
    if (v == null) return setErr(t('form.invalid'));
    if (happened && !/^([01]\d|2[0-3]):[0-5]\d$/.test(happened)) return setErr(t('form.badTime'));
    setErr(null);
    onSubmit(v, channel, note.trim(), happened);
  };
  return (
    <div className="mt-2 rounded-xl bg-canvas p-3 ring-1 ring-inset ring-black/[0.06]">
      {mode === 'differs' && <p className="mb-2 text-[12px] font-medium text-ink">{t('form.original')}</p>}
      {(k === 'prev_contrast_reaction' || k === 'kidney_risk') && (
        <Segmented
          size="sm"
          label={t('form.answer')}
          value={d.tri}
          onChange={(v) => setD({ ...d, tri: v })}
          options={[
            { value: 'yes', label: t('val.yes') },
            { value: 'no', label: t('val.no') },
            { value: 'unknown', label: t('val.unknownOpt') },
          ]}
        />
      )}
      {(k === 'egfr' || k === 'weight') && (
        <div className="grid gap-2 sm:grid-cols-2">
          <div>
            <label htmlFor={ids.a} className={lbl}>
              {t(k === 'egfr' ? 'form.egfr' : 'form.weight')}
            </label>
            <input id={ids.a} type="number" inputMode="decimal" min={0} max={k === 'egfr' ? 200 : 399} className={field} value={d.num} onChange={(e) => setD({ ...d, num: e.target.value })} />
          </div>
          {k === 'egfr' && (
            <div>
              <label htmlFor={ids.b} className={lbl}>
                {t('form.egfrDate')}
              </label>
              <input id={ids.b} maxLength={20} className={field} value={d.date} onChange={(e) => setD({ ...d, date: e.target.value })} />
            </div>
          )}
        </div>
      )}
      {k === 'iv_line' && (
        <div>
          <label htmlFor={ids.a} className={lbl}>
            {t('form.ivText')}
          </label>
          <input id={ids.a} maxLength={60} className={field} value={d.text} onChange={(e) => setD({ ...d, text: e.target.value })} />
        </div>
      )}
      {k === 'outside_imaging' && (
        <div className="space-y-2">
          <label className="flex items-center gap-2 text-[12.5px] text-ink">
            <input type="checkbox" checked={d.none} onChange={(e) => setD({ ...d, none: e.target.checked })} />
            {t('form.outsideNone')}
          </label>
          <div>
            <label htmlFor={ids.a} className={lbl}>
              {t('form.outsideText')}
            </label>
            <input id={ids.a} maxLength={120} className={field} disabled={d.none} value={d.text} onChange={(e) => setD({ ...d, text: e.target.value })} />
          </div>
        </div>
      )}
      {mode === 'report' && (
        <div className="mt-2 grid gap-2 sm:grid-cols-3">
          <div>
            <label htmlFor={ids.c} className={lbl}>
              {t('form.channel')}
            </label>
            <select id={ids.c} className={field} value={channel} onChange={(e) => setChannel(e.target.value as Channel)}>
              {CHANNELS.map((c) => (
                <option key={c} value={c}>
                  {channelLabel(t, c)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={ids.d} className={lbl}>
              {t('form.happened')}
            </label>
            <input id={ids.d} type="time" className={field} value={happened} onChange={(e) => setHappened(e.target.value)} />
          </div>
          <div>
            <label htmlFor={ids.e} className={lbl}>
              {t('form.note')}
            </label>
            <input id={ids.e} maxLength={120} className={field} value={note} onChange={(e) => setNote(e.target.value)} />
          </div>
        </div>
      )}
      {err && (
        <p role="alert" className="mt-2 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
      <div className="mt-2 flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onCancel} disabled={busy}>
          {t('common.cancel')}
        </Button>
        <Button size="sm" variant="primary" onClick={submit} disabled={busy}>
          {t('act.save')}
        </Button>
      </div>
    </div>
  );
}

function DecisionForm({ busy, onCancel, onSubmit }: { busy: boolean; onCancel: () => void; onSubmit: (choice: 'use' | 'repeat', reason: string) => void }) {
  const { t } = useT();
  const id = useId();
  const [choice, setChoice] = useState<'use' | 'repeat'>('use');
  const [reason, setReason] = useState('');
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="mt-2 rounded-xl bg-canvas p-3 ring-1 ring-inset ring-black/[0.06]">
      <Segmented size="sm" label={t('dec.title')} value={choice} onChange={setChoice} options={[{ value: 'use', label: t('dec.use') }, { value: 'repeat', label: t('dec.repeat') }]} />
      <label htmlFor={id} className={`mt-2 block ${lbl}`}>
        {t('dec.reason')}
      </label>
      <textarea id={id} rows={2} maxLength={200} className={field} value={reason} onChange={(e) => setReason(e.target.value)} />
      {err && (
        <p role="alert" className="mt-2 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
      <div className="mt-2 flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onCancel} disabled={busy}>
          {t('common.cancel')}
        </Button>
        <Button
          size="sm"
          variant="primary"
          disabled={busy}
          onClick={() => (choice === 'repeat' && reason.trim().length < 3 ? setErr(t('dec.needReason')) : onSubmit(choice, reason.trim()))}
        >
          {t('act.save')}
        </Button>
      </div>
    </div>
  );
}

/** The readiness card: each item with its value, whether it was reported or checked, and where it came from. */
export function ReadinessCard({ view, onView }: { view: CaseView; onView: (v: CaseView) => void }) {
  const be = useBackend();
  const { t } = useT();
  const [open, setOpen] = useState<{ key: FactKey; mode: 'report' | 'differs' | 'decide' } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const canRecord = be.can('readiness:record');
  const canCheck = be.can('readiness:check');
  const canDecide = be.can('clinical:decide');
  const { kind, id } = view;

  const run = async (call: () => Promise<CaseView>) => {
    setBusy(true);
    setErr(null);
    try {
      onView(await call());
      setOpen(null);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const minuteOf = (hm: string) => {
    const [h, m] = hm.split(':').map(Number);
    return h * 60 + m;
  };

  return (
    <section aria-labelledby="readiness-card-title">
      <h3 id="readiness-card-title" className="text-[14px] font-semibold text-ink">
        {t('case.readiness')}
      </h3>
      <p className="mt-0.5 text-[12px] text-muted">
        {t(view.rule.await_egfr ? 'case.ruleWaits' : 'case.ruleNoWait')} · {t(view.rule.hold_until === 'checked' ? 'case.ruleChecked' : 'case.ruleReported')}
      </p>
      {err && (
        <p role="alert" className="mt-2 rounded-lg bg-red-50 px-3 py-2 text-[12px] font-medium text-red-800">
          {err}
        </p>
      )}
      <div className="mt-2 divide-y divide-black/[0.06]">
        {view.facts.map((f) => {
          const label = factLabel(t, f.key);
          const value = valueText(t, f.key, f.value);
          const reportedValue = valueText(t, f.key, f.reported_value);
          const decision = f.key === 'outside_imaging' ? view.outside_imaging_decision : null;
          const hasOutside = f.key === 'outside_imaging' && f.value != null && typeof f.value === 'object' && 'text' in f.value;
          return (
            <fieldset key={f.key} className="min-w-0 py-2.5">
              <legend className="float-left mr-2 text-[13px] font-semibold text-ink">{label}</legend>
              <div className="flex flex-wrap items-center gap-2">
                <Chip state={f.state} />
                {value && <span className="text-[13px] font-medium text-ink">{value}</span>}
              </div>
              <div className="clear-left mt-1 space-y-0.5 text-[11.5px] text-ink-2">
                {f.channel && <p>{t('case.source', { how: channelLabel(t, f.channel), by: f.recorded_by ?? '—', happened: hhmm(f.happened_at), recorded: hhmm(f.recorded_at) })}</p>}
                {f.checked_by && <p>{t('case.checkedBy', { by: f.checked_by, at: hhmm(f.checked_at) })}</p>}
                {f.state === 'differs' && reportedValue && <p className="font-medium text-red-800">{t('case.reportedWas', { value: reportedValue })}</p>}
                {f.needs_ack && <p className="font-medium text-amber-900">{t('case.needsAck')}</p>}
                {f.ack_by && <p>{t('case.ackBy', { by: f.ack_by })}</p>}
                {decision && <p className="font-medium text-ink">{t('dec.made', { choice: t(decision.choice === 'use' ? 'dec.use' : 'dec.repeat'), by: decision.by ?? '—' }) + (decision.reason ? ` · ${decision.reason}` : '')}</p>}
                {f.state === 'reported' && canCheck && view.arrived == null && <p>{t('case.checkAfterArrival')}</p>}
              </div>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {canRecord && f.state !== 'checked' && f.state !== 'differs' && (
                  <Button size="sm" variant="secondary" disabled={busy} ariaLabel={`${t(f.state === 'reported' ? 'act.update' : 'act.add')} — ${label}`} onClick={() => setOpen({ key: f.key, mode: 'report' })}>
                    {t(f.state === 'reported' ? 'act.update' : 'act.add')}
                  </Button>
                )}
                {canCheck && f.state === 'reported' && view.arrived != null && (
                  <>
                    <Button size="sm" variant="secondary" icon={Check} disabled={busy} ariaLabel={`${t('act.matches')} — ${label}`} onClick={() => void run(() => api.checkFact(kind, id, f.key, { matches: true }))}>
                      {t('act.matches')}
                    </Button>
                    <Button size="sm" variant="ghost" icon={AlertTriangle} disabled={busy} ariaLabel={`${t('act.differs')} — ${label}`} onClick={() => setOpen({ key: f.key, mode: 'differs' })}>
                      {t('act.differs')}
                    </Button>
                  </>
                )}
                {canDecide && f.needs_ack && (
                  <Button size="sm" variant="primary" disabled={busy} ariaLabel={`${t('act.ack')} — ${label}`} onClick={() => void run(() => api.acknowledgeFact(kind, id, f.key))}>
                    {t('act.ack')}
                  </Button>
                )}
                {canDecide && hasOutside && !decision && (
                  <Button size="sm" variant="primary" disabled={busy} ariaLabel={`${t('act.decide')} — ${label}`} onClick={() => setOpen({ key: f.key, mode: 'decide' })}>
                    {t('act.decide')}
                  </Button>
                )}
              </div>
              {open?.key === f.key && open.mode !== 'decide' && (
                <FactForm
                  fact={f}
                  mode={open.mode}
                  busy={busy}
                  onCancel={() => setOpen(null)}
                  onSubmit={(value, channel, note, happened) =>
                    void run(() =>
                      open.mode === 'differs'
                        ? api.checkFact(kind, id, f.key, { matches: false, original_value: value })
                        : api.reportFact(kind, id, f.key, { value, channel, ...(note ? { note } : {}), ...(happened ? { happened_at_minute: minuteOf(happened) } : {}) }),
                    )
                  }
                />
              )}
              {open?.key === f.key && open.mode === 'decide' && (
                <DecisionForm busy={busy} onCancel={() => setOpen(null)} onSubmit={(choice, reason) => void run(() => api.outsideImagingDecision(kind, id, choice, reason))} />
              )}
            </fieldset>
          );
        })}
      </div>
    </section>
  );
}
