import { Activity, Ambulance, Brain, CircleAlert, Clock, DoorOpen, Hospital, Loader, ShieldAlert, ShieldCheck, Siren, Sparkles, Users, Wind } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { ApiError, api, newIdempotencyKey } from '../../api/client';
import type { ApiEmergencyType, ApiMachineId, EmergencyArrival, EmergencyCaseResponse, WhatIfResponse } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import { EMERGENCY_LABEL } from '../../lib/backendView';
import { clock, cn, fixed } from '../../lib/format';
import { Badge, Button, Modal, Segmented } from '../layout/primitives';
import { ReadinessList } from './EmergencyBoard';

// awaitEgfr mirrors the server's demonstration protocol settings (each department sets its own).
const TYPES: { value: ApiEmergencyType; icon: typeof Brain; hint: string; awaitEgfr: boolean }[] = [
  { value: 'stroke', icon: Brain, hint: 'Stroke CT (NCCT + CTA), eGFR not awaited', awaitEgfr: false },
  { value: 'trauma', icon: CircleAlert, hint: 'Whole-body trauma pan-scan with contrast', awaitEgfr: false },
  { value: 'pulmonary_embolism', icon: Wind, hint: 'CT pulmonary angiography', awaitEgfr: true },
  { value: 'acute_abdomen', icon: Activity, hint: 'Abdomen / pelvis with contrast', awaitEgfr: true },
];

type Mode = 'door' | 'prealert';
type ReadyAnswer = 'unknown' | 'no' | 'yes';
type ReadyState = { iv_in_situ: ReadyAnswer; contrast_screened: ReadyAnswer; egfr_available: ReadyAnswer };
// Never assume readiness has been checked: both ED-door and pre-alert start at "Not known" so clicking through
// never records unverified checks as done.
const READY_INITIAL: ReadyState = { iv_in_situ: 'unknown', contrast_screened: 'unknown', egfr_available: 'unknown' };
const toTriBool = (v: ReadyAnswer): boolean | null => (v === 'yes' ? true : v === 'no' ? false : null);
const READY_OPTIONS: { value: ReadyAnswer; label: string }[] = [
  { value: 'unknown', label: 'Not known' },
  { value: 'no', label: 'No' },
  { value: 'yes', label: 'Yes' },
];
const CASE_SUMMARY: Record<WhatIfResponse['case_type'], string> = {
  both_idle: 'both CT rooms are free',
  case1: 'one CT room frees up clearly sooner',
  case2: 'both CT rooms are busy with similar time left',
  single: 'only one CT room is compatible',
};
const ETAS = [5, 10, 15, 20, 30, 45];

const errText = (e: unknown) => {
  if (e instanceof ApiError) {
    if (e.code === 'stale_schedule_version' || e.status === 409) return `${e.message}. The live schedule changed while you were reviewing — re-check the proposal.`;
    if (e.status === 403) return 'Your role is not allowed to do this. An authorised radiologist or chief radiographer must approve.';
    return e.message;
  }
  return 'Unexpected error';
};

export function BackendEmergencyModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const be = useBackend();
  const { t: T } = useT();
  const toast = useToast();
  const [type, setType] = useState<ApiEmergencyType>('stroke');
  const [mode, setModeRaw] = useState<Mode>('door');
  const [eta, setEta] = useState(15);
  const [source, setSource] = useState<'ems' | 'referral'>('ems');
  const [ready, setReady] = useState<ReadyState>(READY_INITIAL);
  const [manual, setManual] = useState<ApiMachineId | null>(null);
  const [previewFor, setPreview] = useState<{ key: string; data: WhatIfResponse } | null>(null);
  const [previewErr, setPreviewErr] = useState<{ key: string; msg: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [proposal, setProposal] = useState<EmergencyCaseResponse | null>(null);
  const createKey = useRef(newIdempotencyKey());
  const approveKey = useRef(newIdempotencyKey());
  const canCreate = be.can('emergency:create');
  const canApprove = be.can('scheduler:approve');
  const activeVersion = be.snapshot?.schedule.active_version ?? 0;

  const readyPayload: Pick<EmergencyArrival, 'iv_in_situ' | 'contrast_screened' | 'egfr_available'> = {
    iv_in_situ: toTriBool(ready.iv_in_situ),
    contrast_screened: toTriBool(ready.contrast_screened),
    egfr_available: toTriBool(ready.egfr_available),
  };
  const arrival: EmergencyArrival = mode === 'prealert' ? { eta_min: eta, source, ...readyPayload } : readyPayload;
  const key = JSON.stringify([type, arrival]);
  const preview = previewFor?.key === key ? previewFor.data : null;
  const loading = open && !proposal && canCreate && !preview && previewErr?.key !== key;
  const typeInfo = TYPES.find((x) => x.value === type);
  useEffect(() => {
    if (!open || proposal || !canCreate) return;
    let cancelled = false;
    const [t, a] = JSON.parse(key) as [ApiEmergencyType, EmergencyArrival];
    const timer = window.setTimeout(() => {
      api.emergencyWhatIf(t, a).then(
        (p) => !cancelled && setPreview({ key, data: p }),
        (e) => !cancelled && setPreviewErr({ key, msg: errText(e) }),
      );
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, key, proposal, canCreate]);

  const setMode = (m: Mode) => {
    setModeRaw(m);
    setReady(READY_INITIAL);
    setManual(null);
  };

  if (!open) return null;

  const close = () => {
    setManual(null);
    setModeRaw('door');
    setReady(READY_INITIAL);
    setPreview(null);
    setPreviewErr(null);
    setProposal(null);
    setErr(null);
    createKey.current = newIdempotencyKey();
    approveKey.current = newIdempotencyKey();
    onClose();
  };

  const selected = manual ?? preview?.recommended_machine ?? null;
  const opt = preview?.options.find((o) => o.machine_id === selected);

  const propose = async () => {
    if (!selected) return;
    setBusy(true);
    setErr(null);
    try {
      const forced = manual && manual !== preview?.recommended_machine ? manual : null;
      const res = await api.createEmergency(type, forced, createKey.current, arrival);
      setProposal(res);
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const approve = async () => {
    if (!proposal) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await api.approveEmergency(proposal.id, activeVersion, approveKey.current, 'Approved from Live Orchestrator');
      const room = res.machine_id ?? res.recommended_machine;
      toast.push({
        tone: 'critical',
        title: res.arrived == null ? `${res.code} ${EMERGENCY_LABEL[type]}: ${room} held for arrival ~${clock(res.door)}` : `${res.code} ${EMERGENCY_LABEL[type]} routed to ${room}`,
        message: `Schedule committed by ${be.user?.full_name} · predicted door-to-CT ${fixed(res.predicted_door_to_ct)} min · the CT team was briefed · active scans were not interrupted.`,
      });
      close();
      void be.refresh();
    } catch (e) {
      setErr(errText(e));
      void be.refresh();
    } finally {
      setBusy(false);
    }
  };

  const reject = async () => {
    if (!proposal) return;
    setBusy(true);
    try {
      await api.rejectEmergency(proposal.id, 'Rejected from Live Orchestrator');
      toast.push({ tone: 'info', title: `${proposal.code} routing proposal rejected`, message: 'The active schedule is unchanged.' });
      close();
      void be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const changes = proposal?.proposed_plan?.changes;
  const t = be.snapshot?.clock.minute ?? 0;

  return (
    <Modal
      open={open}
      onClose={close}
      wide
      title={
        <div className="flex items-center gap-3">
          <span className="grid h-10 w-10 place-items-center rounded-2xl bg-danger text-white shadow-[0_8px_18px_-8px_rgba(220,38,38,0.7)]">
            <Siren className="h-5 w-5" aria-hidden />
          </span>
          <div>
            <div className="text-[17px] font-semibold tracking-[-0.01em] text-ink">{proposal ? `${proposal.code} — authorize routing${proposal.arrived == null ? ` · arriving ~${clock(proposal.door)}` : ''}` : 'Register Emergency — routing preview'}</div>
            <div className="num text-[12.5px] text-muted">
              Simulated time {clock(t)} · {proposal ? `proposal v${proposal.proposed_plan?.version} on active v${activeVersion}` : 'Routing preview on the live queue — nothing is saved yet'}
            </div>
          </div>
        </div>
      }
      footer={
        <>
          <span className="mr-auto flex items-center gap-1.5 text-[12px] text-muted">
            <ShieldCheck className="h-4 w-4 text-success" aria-hidden />
            {T('em.humanApproval')}
          </span>
          <Button variant="secondary" onClick={close}>
            {proposal ? 'Close' : 'Cancel'}
          </Button>
          {!proposal ? (
            <Button variant="danger" icon={Siren} onClick={() => void propose()} disabled={!canCreate || !selected || busy || loading}>
              {busy ? 'Proposing…' : 'Propose Re-Route'}
            </Button>
          ) : (
            <>
              <Button variant="secondary" onClick={() => void reject()} disabled={!canApprove || busy || proposal.status !== 'proposed'}>
                Reject
              </Button>
              <Button variant="danger" icon={ShieldCheck} onClick={() => void approve()} disabled={!canApprove || busy || proposal.status !== 'proposed'}>
                {busy ? 'Committing…' : 'Approve & Commit'}
              </Button>
            </>
          )}
        </>
      }
    >
      <div className="space-y-5">
        {!canCreate && (
          <p className="flex items-center gap-2 rounded-xl bg-amber-50 px-3 py-2 text-[12.5px] font-medium text-amber-800">
            <ShieldAlert className="h-4 w-4" aria-hidden /> Your role ({be.user?.role.replace(/_/g, ' ')}) cannot register emergencies.
          </p>
        )}
        {(err ?? (previewErr?.key === key ? previewErr.msg : null)) && (
          <p role="alert" className="rounded-xl bg-red-50 px-3 py-2 text-[12.5px] font-medium text-red-800">
            {err ?? previewErr?.msg}
          </p>
        )}

        {!proposal && canCreate && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <Segmented label="Emergency type" value={type} onChange={(v) => (setType(v), setManual(null))} options={TYPES.map((x) => ({ value: x.value, label: EMERGENCY_LABEL[x.value], icon: x.icon }))} />
              <span className="text-[12.5px] text-muted">{typeInfo?.hint}</span>
            </div>
            <fieldset className="rounded-2xl bg-canvas p-3.5">
              <legend className="sr-only">Arrival and CT readiness</legend>
              <div className="flex flex-wrap items-center gap-2.5">
                <Segmented
                  size="sm"
                  label="Arrival"
                  value={mode}
                  onChange={setMode}
                  options={[
                    { value: 'door', label: 'At the ED door now', icon: DoorOpen },
                    { value: 'prealert', label: 'Pre-alert (on the way)', icon: Ambulance },
                  ]}
                />
                {mode === 'prealert' && (
                  <>
                    <Segmented size="sm" label="Expected arrival in minutes" value={eta} onChange={(v) => (setEta(v), setManual(null))} options={ETAS.map((m) => ({ value: m, label: `${m} min` }))} />
                    <Segmented
                      size="sm"
                      label="Pre-alert from"
                      value={source}
                      onChange={setSource}
                      options={[
                        { value: 'ems', label: 'Ambulance (1669)', icon: Ambulance },
                        { value: 'referral', label: 'Referring hospital', icon: Hospital },
                      ]}
                    />
                  </>
                )}
              </div>
              <div className="mt-3 space-y-2 text-[12.5px] text-ink-2">
                <div className="font-semibold text-ink">CT readiness checks (starts at Not known until confirmed):</div>
                <div className="grid gap-2 sm:grid-cols-3">
                  {(
                    [
                      ['iv_in_situ', 'IV line in place'],
                      ['contrast_screened', 'Contrast safety screen'],
                      ['egfr_available', 'Kidney function (eGFR)'],
                    ] as const
                  ).map(([k, label]) => (
                    <div key={k} className="flex flex-col gap-1 rounded-xl bg-white px-2.5 py-2 ring-1 ring-inset ring-black/[0.06]">
                      <span className="text-[12px] font-medium text-ink">{label}</span>
                      <Segmented
                        size="sm"
                        full
                        label={label}
                        value={ready[k]}
                        onChange={(v) => (setReady((r) => ({ ...r, [k]: v })), setManual(null))}
                        options={READY_OPTIONS}
                      />
                    </div>
                  ))}
                </div>
              </div>
              {ready.egfr_available !== 'yes' && !typeInfo?.awaitEgfr && <p className="mt-2 text-[11.5px] text-muted">This pathway does not wait for an eGFR result (department protocol setting).</p>}
              <p className="mt-1.5 text-[11.5px] text-muted">
                {mode === 'prealert'
                  ? 'The room is held for the expected arrival once a radiologist or chief radiographer approves; staff are called in while the patient is on the way. Items left Not known or set to No are planned as ED work after arrival until confirmed.'
                  : 'Items left Not known or set to No are planned as ED preparation until confirmed done on the Emergency board.'}
              </p>
            </fieldset>
            {loading ? (
              <div className="flex items-center justify-center gap-2 rounded-2xl bg-canvas py-12 text-[13px] text-muted">
                <Loader className="h-4 w-4 animate-spin" aria-hidden /> Solving routing options on the live queue…
              </div>
            ) : !preview ? null : (
              <>
                <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Choose CT machine">
                  {preview.options.map((o) => {
                    const isSel = o.machine_id === selected;
                    const isRec = o.machine_id === preview.recommended_machine;
                    const a = o.analysis;
                    const c = o.changes;
                    return (
                      <button
                        key={o.machine_id}
                        type="button"
                        role="radio"
                        aria-checked={isSel}
                        disabled={!o.compatible}
                        data-autofocus={isRec ? true : undefined}
                        onClick={() => setManual(o.machine_id)}
                        className={cn('rounded-2xl p-4 text-left ring-1 ring-inset transition-all duration-200 disabled:opacity-50', isSel ? 'bg-red-50/60 ring-2 ring-danger/60' : 'bg-white ring-black/[0.08] hover:bg-canvas')}
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-[16px] font-semibold text-ink">{o.machine_id}</span>
                          {!o.compatible ? <Badge tone="warning">Not compatible</Badge> : isRec ? <Badge tone="primary" icon={Sparkles}>AI recommended</Badge> : <Badge tone="neutral">Alternative</Badge>}
                        </div>
                        {!o.compatible ? (
                          <p className="mt-3 text-[12.5px] text-muted">{o.reason}</p>
                        ) : (
                          <div className="mt-3 grid grid-cols-2 gap-3">
                            <div>
                              <div className="text-[11px] text-muted">Door-to-CT estimate</div>
                              <div className={cn('num text-[24px] font-semibold leading-tight tracking-[-0.02em]', (o.door_to_ct_min ?? 99) <= 5 ? 'text-success' : (o.door_to_ct_min ?? 99) <= 12 ? 'text-ink' : 'text-warning')}>
                                {fixed(o.door_to_ct_min)} <span className="text-[13px] font-medium text-muted">min</span>
                              </div>
                              {a && (
                                <div className="num text-[11px] text-subtle">
                                  almost surely under {fixed((o.door_to_ct_min ?? a.door_to_ct_p50) + Math.max(0, a.door_to_ct_p90 - a.door_to_ct_p50))} min
                                  {a.emergencies_ahead ? ` · ${a.emergencies_ahead} earlier emergenc${a.emergencies_ahead === 1 ? 'y' : 'ies'} first` : ''}
                                </div>
                              )}
                            </div>
                            <div>
                              <div className="text-[11px] text-muted">Current activity</div>
                              <div className="num text-[15px] font-semibold text-ink">{a?.busy ? `${a.active_phase} · ${fixed(a.remaining_scan_min)} min scan left` : 'Room free'}</div>
                              <div className="num text-[11px] text-subtle">{a?.busy ? `${a.active_label ?? ''} · room ready ~${clock(a.available_at)}` : 'No active scan'}</div>
                            </div>
                            <div>
                              <div className="text-[11px] text-muted">Affected queued patients</div>
                              <div className="num text-[15px] font-semibold text-ink">{c?.affected_count ?? 0}</div>
                            </div>
                            <div>
                              <div className="text-[11px] text-muted">Predicted queue delay</div>
                              <div className="num text-[15px] font-semibold text-ink">
                                +{fixed(c?.avg_delay_min ?? 0)} <span className="text-[11.5px] font-normal text-muted">avg</span> · +{fixed(c?.max_delay_min ?? 0)} <span className="text-[11.5px] font-normal text-muted">max</span>
                              </div>
                            </div>
                          </div>
                        )}
                      </button>
                    );
                  })}
                </div>
                <div className="rounded-2xl bg-canvas p-4">
                  <div className="text-[13px] font-semibold text-ink">
                    Why {preview.recommended_machine ?? '—'}? · {CASE_SUMMARY[preview.case_type] ?? 'Routing comparison'}
                  </div>
                  <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-[12px] leading-snug text-ink-2">
                    {preview.rationale.slice(0, 5).map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                  </ul>
                  {opt?.solver && (
                    <details className="mt-2 text-[11.5px] text-subtle">
                      <summary className="cursor-pointer font-medium text-muted hover:text-ink">Details</summary>
                      <div className="num mt-1 space-y-0.5 pl-1">
                        <div>
                          Solver: CP-SAT {opt.solver.status.toLowerCase()} in {opt.solver.solve_ms} ms · window {opt.solver.window} · case {preview.case_type}
                        </div>
                        {opt.analysis && (
                          <div>
                            {opt.machine_id}: door-to-CT P50 {fixed(opt.analysis.door_to_ct_p50)} min / P90 {fixed(opt.analysis.door_to_ct_p90)} min · room free P50 {clock(opt.analysis.available_at)} / P90 {clock(opt.analysis.available_p90)}
                          </div>
                        )}
                      </div>
                    </details>
                  )}
                </div>
              </>
            )}
          </>
        )}

        {proposal && (
          <>
            <div className="grid gap-3 sm:grid-cols-4">
              {[
                ['Routed to', proposal.recommended_machine ?? '—'],
                ['Door-to-CT (pred.)', `${fixed(proposal.predicted_door_to_ct)} min`],
                ['Patients re-timed', String(changes?.affected_count ?? 0)],
                ['Avg / max delay', `+${fixed(changes?.avg_delay_min ?? 0)} / +${fixed(changes?.max_delay_min ?? 0)} min`],
              ].map(([k, v]) => (
                <div key={k} className="rounded-2xl bg-canvas px-4 py-3">
                  <div className="text-[11px] text-muted">{k}</div>
                  <div className="num mt-0.5 text-[17px] font-semibold text-ink">{v}</div>
                </div>
              ))}
            </div>
            <div className="rounded-2xl bg-canvas p-4">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-[13px] font-semibold text-ink">
                  <Users className="h-4 w-4 text-muted" aria-hidden />
                  Re-timed patients in proposal v{proposal.proposed_plan?.version}
                </div>
                <span className="num text-[12px] text-muted">total queue delay {fixed(changes?.total_delay_patient_min ?? 0, 0)} patient-min</span>
              </div>
              {!changes?.affected?.length ? (
                <p className="mt-2 text-[12.5px] text-muted">No queued patient is delayed by this proposal.</p>
              ) : (
                <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
                  {changes.affected.slice(0, 10).map((a) => (
                    <li key={a.exam_id} className="flex items-center justify-between gap-2 rounded-lg bg-white px-2.5 py-1.5 text-[12px]">
                      <span className="truncate font-mono font-semibold text-ink">{a.label}</span>
                      <span className="num shrink-0 text-muted">
                        {a.old_start ?? '—'} → {a.new_start}
                        {a.moved_machine && <span className="ml-1 text-teal">→ {a.to_machine}</span>}
                      </span>
                      <span className={cn('num shrink-0 font-semibold', (a.shift_min ?? 0) > 0 ? 'text-warning' : 'text-success')}>
                        {(a.shift_min ?? 0) > 0 ? '+' : ''}
                        {fixed(a.shift_min ?? 0)} min
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {proposal.readiness && (
              <div className="rounded-2xl bg-canvas p-4">
                <div className="text-[13px] font-semibold text-ink">CT readiness</div>
                <ReadinessList items={proposal.readiness} className="mt-2" />
              </div>
            )}
            {!canApprove && (
              <p className="flex items-center gap-2 rounded-xl bg-amber-50 px-3 py-2 text-[12.5px] font-medium text-amber-800">
                <ShieldAlert className="h-4 w-4" aria-hidden /> Proposal saved and awaiting authorization by a radiologist or chief radiographer. It is listed under Pending approvals.
              </p>
            )}
          </>
        )}

        <p className="flex items-start gap-2 text-[12px] leading-relaxed text-muted">
          <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          The emergency enters the chosen scanner after the active patient finishes scan and turnover. Approval creates a new immutable schedule version (rollback available). Estimates come from synthetic data and are not clinical guarantees.
        </p>
      </div>
    </Modal>
  );
}
