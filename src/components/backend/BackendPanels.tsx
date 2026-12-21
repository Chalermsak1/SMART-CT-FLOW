import { Ambulance, ChevronDown, CircleCheck, ClipboardList, Droplet, FlaskConical, Gauge, History, Hospital, Hourglass, Loader, Magnet, Navigation, ShieldCheck, Siren, Stethoscope, Syringe, TrafficCone, TriangleAlert } from 'lucide-react';
import { useState } from 'react';
import { ApiError, api, newIdempotencyKey } from '../../api/client';
import type { ExamBrief, Kpis, PendingPlan, PlanChanges, Snapshot, TransferMilestoneKey, TransferSnapshot } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import type { MessageKey } from '../../i18n';
import { CATEGORY_CLASS, EMERGENCY_LABEL, examLabel } from '../../lib/backendView';
import { CLASS_TONE, clock, cn, countdown, fixed, pct } from '../../lib/format';
import { KpiShell } from '../dashboard/KpiCards';
import { Badge, Button, Card, CardHeader, Progress } from '../layout/primitives';
import type { Tone } from '../layout/primitives';
import { PriorityControl } from './PriorityControl';
import { NewReferralButton, TransferActions } from './TransferControls';
import { VersionHistory } from './VersionHistory';

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');

// ── KPIs ─────────────────────────────────────────────────────────────────────

export function BackendKpis({ k }: { k: Kpis }) {
  const b = k.bottleneck;
  const sev: 'ok' | 'watch' | 'alert' = !b ? 'ok' : b.score >= 1.5 ? 'alert' : b.score >= 1 ? 'watch' : 'ok';
  const sevTone = sev === 'alert' ? 'text-warning bg-warning/10' : sev === 'watch' ? 'text-amber-700 bg-amber-100/70' : 'text-success bg-success/10';
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <KpiShell icon={CircleCheck} label="Daily Progress" tone="bg-primary/10 text-primary" footer={<>{k.remaining} remaining · {k.in_progress} in room · {k.emergencies_completed}/{k.emergencies_total} emergencies scanned · est. finish {k.est_finish !== null ? clock(k.est_finish) : '—'}</>}>
        <div className="num flex items-baseline gap-1">
          <span className="text-[34px] font-semibold leading-none tracking-[-0.02em] text-ink">{k.completed}</span>
          <span className="text-[17px] font-medium text-subtle">/ {k.total_scheduled}</span>
          <span className="ml-auto text-[13px] font-semibold text-primary">{pct(k.completed / Math.max(1, k.total_scheduled))}</span>
        </div>
        <Progress value={k.completed / Math.max(1, k.total_scheduled)} className="mt-3 h-2" label="Daily progress" />
      </KpiShell>

      <KpiShell icon={Hourglass} label="Average Wait Time" tone="bg-teal/10 text-teal" footer={<>9 in 10 under {fixed(k.p90_wait_min)} min · emergency door-to-CT avg {fixed(k.avg_door_to_ct_min)} min</>}>
        <div className="num flex items-baseline gap-1">
          <span className="text-[34px] font-semibold leading-none tracking-[-0.02em] text-ink">{fixed(k.avg_wait_min)}</span>
          <span className="text-[15px] font-medium text-subtle">min</span>
          <span className="ml-auto rounded-full bg-black/[0.04] px-2 py-0.5 text-[12px] font-semibold text-ink-2">{fixed(k.throughput_per_hour)} / h</span>
        </div>
        <div className="mt-3 text-[11.5px] text-subtle">Ready → room-in, scanned patients today</div>
      </KpiShell>

      <KpiShell icon={Gauge} label="Machine Utilization" tone="bg-primary/10 text-primary" footer="Room occupied ÷ elapsed service time (room-in → room ready)">
        <div className="space-y-2.5">
          {Object.keys(k.utilization).sort().map((m, i) => (
            <div key={m}>
              <div className="num flex items-baseline justify-between text-[13px]">
                <span className="font-medium text-ink-2">{m}</span>
                <span className="text-[20px] font-semibold leading-none tracking-[-0.01em] text-ink">{pct(k.utilization[m] ?? 0)}</span>
              </div>
              <Progress value={k.utilization[m] ?? 0} tone={i % 2 === 0 ? 'primary' : 'teal'} className="mt-1.5 h-1.5" label={`${m} utilization`} />
            </div>
          ))}
        </div>
      </KpiShell>

      <KpiShell icon={TriangleAlert} label="Bottleneck Status" tone={sevTone}>
        <div className={cn('text-[20px] font-semibold leading-tight tracking-[-0.01em]', sev === 'ok' ? 'text-success' : 'text-amber-700')}>{b ? (sev === 'ok' ? 'Flow stable' : b.label) : 'Flow stable'}</div>
        <div className="mt-1.5 text-[12.5px] leading-snug text-muted">{b ? `${b.label}: avg ${fixed(b.mean)} min, 9 in 10 under ${fixed(b.p90)} min (target ${fixed(b.target, 0)} min)` : 'Not enough completed patients yet'}</div>
        <div className="mt-2.5 flex gap-1" aria-hidden>
          {['ok', 'watch', 'alert'].map((s, i) => (
            <span key={s} className={cn('h-1.5 flex-1 rounded-full', ['ok', 'watch', 'alert'].indexOf(sev) >= i ? (i === 0 ? 'bg-success' : 'bg-warning') : 'bg-black/[0.07]')} />
          ))}
        </div>
      </KpiShell>
    </div>
  );
}

// ── Approvals + emergencies ──────────────────────────────────────────────────


const PLAN_KIND_LABEL: Record<string, MessageKey> = {
  transfer: 'appr.kind.transfer',
  reoptimize: 'appr.kind.reoptimize',
  downtime: 'appr.kind.downtime',
  batching: 'appr.kind.batching',
  rollback: 'appr.kind.rollback',
  emergency: 'appr.kind.emergency',
};

function PlanRow({ p, snap }: { p: PendingPlan; snap: Snapshot }) {
  const be = useBackend();
  const { t } = useT();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<PlanChanges | null>(null);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const active = snap.schedule.active_version;
  const stale = p.based_on_version !== active;
  const em = p.emergency_case_id ? snap.emergencies.find((e) => e.id === p.emergency_case_id) : undefined;
  const canApprove = be.can('scheduler:approve');
  const hasDelay = (p.delayed_count ?? 0) > 0 || (p.max_delay_min ?? 0) > 0;
  const cleanReason = p.reason.replace(/\s*\(auto-buffer\)/gi, '');

  const run = async (what: 'approve' | 'reject' | 'review' | 'repreview') => {
    if (what === 'review' && detail) {
      setReviewOpen((v) => !v);
      setReviewed(true);
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      if (what === 'repreview' && em) {
        const res = await api.previewEmergency(em.id);
        setConflict(false);
        setDetail(null);
        setReviewOpen(false);
        setReviewed(false);
        toast.push({ tone: 'info', title: `${em.code} re-previewed`, message: `New proposal v${res.proposed_plan?.version} on the current queue — review and approve.` });
        await be.refresh();
      } else if (what === 'review') {
        const d = await api.plan(p.id);
        setDetail(d.changes);
        setReviewOpen(true);
        setReviewed(true);
      } else if (what === 'approve') {
        if (em) await api.approveEmergency(em.id, active, newIdempotencyKey(), 'Approved from approvals panel');
        else await api.approvePlan(p.id, active, newIdempotencyKey(), 'Approved from approvals panel');
        toast.push({ tone: 'success', title: `Schedule v${p.version} approved`, message: `${p.affected} patients re-timed · committed by ${be.user?.full_name}` });
        await be.refresh();
      } else {
        if (em) await api.rejectEmergency(em.id, 'Rejected from approvals panel');
        else await api.rejectPlan(p.id, 'Rejected from approvals panel');
        toast.push({ tone: 'info', title: `Proposal v${p.version} rejected`, message: 'The active schedule is unchanged.' });
        await be.refresh();
      }
    } catch (e) {
      setErr(errText(e));
      if (e instanceof ApiError && e.status === 409) setConflict(true);
      await be.refresh();
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className={cn('rounded-xl border px-3 py-2.5', em ? 'border-danger/25 bg-red-50/40' : 'border-black/[0.06] bg-white')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="num text-[13px] font-semibold text-ink">v{p.version}</span>
            <Badge tone={em ? 'danger' : 'neutral'}>{em ? `${em.code} ${EMERGENCY_LABEL[em.type]}` : (PLAN_KIND_LABEL[p.kind] ? t(PLAN_KIND_LABEL[p.kind]) : p.kind)}</Badge>
            {stale ? <Badge tone="warning">{t('appr.staleBadge', { v: p.based_on_version ?? '—' })}</Badge> : <Badge tone="success">{t('appr.basedOn', { v: active })}</Badge>}
          </div>
          <div className="mt-0.5 text-[12px] text-muted" title={cleanReason}>
            {cleanReason}
          </div>
          <div className="num mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px] font-medium text-ink-2">
            <span>{p.affected === 1 ? t('appr.retimedOne') : t('appr.retimed', { n: p.affected })}</span>
            {hasDelay ? (
              <span className="text-amber-800">
                {t('appr.delay', { avg: fixed(p.avg_delay_min ?? 0), max: fixed(p.max_delay_min ?? 0) })}
              </span>
            ) : p.affected > 0 ? (
              <span className="text-success">{t('appr.noDelay')}</span>
            ) : null}
          </div>
        </div>
        <div className="flex flex-wrap shrink-0 gap-1.5">
          <Button size="sm" variant={reviewed ? 'ghost' : 'secondary'} onClick={() => void run('review')} disabled={busy}>
            {reviewOpen ? t('appr.hideReview') : t('appr.review')}
          </Button>
          <Button size="sm" variant="secondary" onClick={() => void run('reject')} disabled={busy || !canApprove}>
            {t('appr.reject')}
          </Button>
          <Button
            size="sm"
            variant={em ? 'danger' : 'primary'}
            icon={ShieldCheck}
            onClick={() => void run('approve')}
            disabled={busy || !canApprove || stale || !reviewed}
            title={
              stale
                ? t('appr.stale')
                : !canApprove
                  ? t('appr.cannotApprove')
                  : !reviewed
                    ? t('appr.reviewFirst')
                    : undefined
            }
          >
            {t('appr.approve')}
          </Button>
        </div>
      </div>
      {canApprove && !stale && !reviewed && (
        <p className="mt-1.5 text-[11.5px] text-muted">{t('appr.reviewHint')}</p>
      )}
      {err && (
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <p className="min-w-0 flex-1 text-[12px] font-medium text-red-700">{err}</p>
          {conflict && em && be.can('emergency:create') && (
            <Button size="sm" variant="secondary" onClick={() => void run('repreview')} disabled={busy}>
              {t('appr.repreview')}
            </Button>
          )}
        </div>
      )}
      {reviewOpen && detail && (
        <div className="mt-2 rounded-lg bg-canvas px-2.5 py-2 text-[11.5px] text-ink-2">
          <div className="num">
            {detail.delayed_count} later (avg +{fixed(detail.avg_delay_min)}, max +{fixed(detail.max_delay_min)} min) · {detail.earlier_count} earlier · {detail.moved_count} moved room
          </div>
          <ul className="mt-1 grid gap-x-3 sm:grid-cols-2">
            {(detail.affected ?? []).slice(0, 8).map((a) => (
              <li key={a.exam_id} className="num flex justify-between gap-2">
                <span className="truncate font-mono">{a.label}</span>
                <span className="shrink-0 text-muted">
                  {a.old_start ?? '—'}→{a.new_start}
                  {a.moved_machine ? ` ${a.to_machine}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}

export function ApprovalsPanel({ snap }: { snap: Snapshot }) {
  const be = useBackend();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const { t } = useT();
  const pending = snap.schedule.pending;
  const reoptimize = async () => {
    setBusy(true);
    try {
      const p = await api.optimize('Manual re-optimization from Live Orchestrator');
      toast.push({ tone: 'info', title: `Schedule v${p.version} proposed`, message: `${p.changes.affected_count} patients re-timed — review and approve to commit.` });
      await be.refresh();
    } catch (e) {
      toast.push({ tone: 'warning', title: 'Optimization failed', message: errText(e) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card className="flex h-full flex-col p-5">
      <CardHeader
        icon={ClipboardList}
        tone={pending.length ? 'warning' : 'success'}
        title="Schedule Approvals"
        thai="อนุมัติการเปลี่ยนตาราง"
        subtitle={t('appr.subtitle', { v: snap.schedule.active_version })}
        right={
          be.can('scheduler:optimize') && (
            <Button size="sm" variant="secondary" icon={busy ? Loader : Navigation} onClick={() => void reoptimize()} disabled={busy}>
              {t('appr.reoptimize')}
            </Button>
          )
        }
      />
      <ul className="mt-3 space-y-2">
        {pending.length === 0 && <li className="rounded-xl bg-canvas px-3 py-4 text-center text-[12.5px] text-muted">{t('appr.none')}</li>}
        {pending.map((p) => (
          <PlanRow key={p.id} p={p} snap={snap} />
        ))}
      </ul>
      <button
        type="button"
        onClick={() => setShowHistory((v) => !v)}
        aria-expanded={showHistory}
        className="mt-3 inline-flex items-center gap-1.5 self-start rounded-lg px-1.5 py-1 text-[12.5px] font-semibold text-ink-2 hover:bg-black/[0.04]"
      >
        <History className="h-3.5 w-3.5" aria-hidden />
        {be.can('scheduler:approve') ? t('appr.historyRollback') : t('appr.history')}
        <ChevronDown className={cn('h-3.5 w-3.5 transition-transform', showHistory && 'rotate-180')} aria-hidden />
      </button>
      {showHistory && (
        <div className="mt-1.5">
          <VersionHistory activeVersion={snap.schedule.active_version} />
        </div>
      )}
    </Card>
  );
}

// ── Prep bay ─────────────────────────────────────────────────────────────────

function taskState(e: ExamBrief, kind: string, tr: ReturnType<typeof useT>['t']) {
  const k = e.tasks.find((x) => x.kind === kind);
  if (!k || !k.required) return { label: kind === 'iv_cannulation' ? (e.contrast ? tr('task.lineInPlace') : tr('task.notNeeded')) : tr('task.notNeeded'), tone: kind === 'iv_cannulation' && e.contrast ? 'done' : 'neutral' };
  if (k.status === 'done') return { label: tr('task.done'), tone: 'done' };
  if (k.status === 'waived') return { label: tr('task.waived'), tone: 'done' };
  if (k.status === 'in_progress') return { label: k.bay ? tr('prep.bay', { n: k.bay }) : tr('task.inProgress'), tone: 'progress' };
  return { label: tr('task.pending'), tone: 'pending' };
}

const PHASE: Record<string, { label: MessageKey; tone: Tone }> = {
  scheduled: { label: 'phase.scheduled', tone: 'neutral' },
  arrived: { label: 'phase.arrived', tone: 'neutral' },
  preparing: { label: 'phase.preparing', tone: 'primary' },
  ready: { label: 'phase.ready', tone: 'success' },
};

export function BackendPrepPanel({ snap, t }: { snap: Snapshot; t: number }) {
  const { t: tr } = useT();
  const items = snap.prep.upcoming;
  const shown = items.slice(0, 5);
  return (
    <Card className="flex h-full flex-col p-5">
      <CardHeader icon={Syringe} tone="teal" title="Pre-Scan Prep Bay" thai="เตรียมผู้ป่วยนอกห้อง CT" subtitle={tr('prep.subtitle')} />
      <div className="mt-4 grid grid-cols-3 gap-2">
        {snap.prep.bays.map((b) => (
          <div key={b.bay} className={cn('rounded-xl px-3 py-2 ring-1 ring-inset transition-colors duration-300', b.exam_id ? 'bg-primary/[0.05] ring-primary/20' : 'bg-canvas ring-black/[0.05]')}>
            <div className="flex items-center justify-between">
              <span className="text-[11.5px] font-semibold text-ink-2">{tr('prep.bay', { n: b.bay })}</span>
              <span className={cn('h-1.5 w-1.5 rounded-full', b.exam_id ? 'bg-primary animate-pulse-soft' : 'bg-success')} aria-hidden />
            </div>
            <div className="mt-0.5 truncate font-mono text-[12px] text-ink">{b.exam_id ? b.pseudo_id : <span className="font-sans text-muted">{tr('prep.available')}</span>}</div>
            {b.exam_id && b.started != null && b.expected_end != null && <Progress value={(t - b.started) / Math.max(0.1, b.expected_end - b.started)} className="mt-1.5 h-1" label={`Bay ${b.bay} progress`} />}
          </div>
        ))}
      </div>
      <div className="mt-4 flex items-center justify-between">
        <span className="eyebrow">{tr('prep.upcoming')}</span>
        <span className="num text-[11.5px] text-subtle">{tr('prep.count', { n: items.length })}</span>
      </div>
      <ul className="mt-2 flex-1 space-y-2">
        {shown.length === 0 && <li className="rounded-xl bg-canvas px-3 py-6 text-center text-[13px] text-muted">{tr('prep.none')}</li>}
        {shown.map((e) => {
          const phase = PHASE[e.status];
          const ph = phase ? { label: tr(phase.label), tone: phase.tone } : { label: e.status, tone: 'neutral' as Tone };
          const iv = taskState(e, 'iv_cannulation', tr);
          const egfr = taskState(e, 'lab_egfr', tr);
          const gown = taskState(e, 'gown', tr);
          const req = e.tasks.filter((k) => k.required);
          const progress = e.status === 'ready' ? 1 : req.length ? req.filter((k) => k.status === 'done' || k.status === 'waived').length / req.length : 0;
          const toneCls = (tone: string) => (tone === 'done' ? 'text-success' : tone === 'progress' ? 'text-primary' : tone === 'pending' ? 'text-amber-700' : 'text-muted');
          return (
            <li key={e.exam_id} className="rounded-xl border border-black/[0.05] bg-white px-3 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="font-mono text-[13px] font-semibold text-ink">{e.pseudo_id}</span>
                  <span className={cn('rounded-md px-1.5 py-px text-[10px] font-semibold ring-1 ring-inset', CLASS_TONE[CATEGORY_CLASS[e.category]])}>{CATEGORY_CLASS[e.category]}</span>
                  <span className="truncate text-[12.5px] text-ink-2">{examLabel(e)}</span>
                </div>
                <Badge tone={ph.tone}>{ph.label}</Badge>
              </div>
              <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11.5px] sm:grid sm:grid-cols-3 sm:gap-2">
                <span className="flex min-w-0 items-center gap-1" title={tr('prep.ivTitle')}>
                  <Droplet className="h-3.5 w-3.5 shrink-0 text-subtle" aria-hidden />
                  <span className={cn('truncate', toneCls(iv.tone))}>{tr('prep.iv', { v: iv.label })}</span>
                </span>
                <span className="flex min-w-0 items-center gap-1" title={tr('prep.egfrTitle')}>
                  <FlaskConical className="h-3.5 w-3.5 shrink-0 text-subtle" aria-hidden />
                  <span className={cn('truncate', toneCls(egfr.tone))}>{tr('prep.egfr', { v: egfr.label })}</span>
                </span>
                <span className="flex min-w-0 items-center gap-1" title={tr('prep.metalTitle')}>
                  <Magnet className="h-3.5 w-3.5 shrink-0 text-subtle" aria-hidden />
                  <span className={cn('truncate', toneCls(gown.tone))}>{tr('prep.metal', { v: gown.label })}</span>
                </span>
              </div>
              <div className="mt-2 flex items-center gap-2.5">
                <Progress value={progress} tone={e.status === 'ready' ? 'success' : 'teal'} className="h-1.5" label={`${e.pseudo_id} preparation progress`} />
                <span className="num shrink-0 text-[11.5px] text-muted">
                  {e.arrived === null ? tr('prep.expected', { t: e.expected_arrival !== null ? clock(e.expected_arrival) : '—' }) : tr('prep.arrived', { t: clock(e.arrived) })} · {tr('prep.roomIn', { t: e.projected_start !== null ? clock(e.projected_start) : '—' })} · {e.machine_id ?? '—'}
                </span>
              </div>
            </li>
          );
        })}
      </ul>
      {items.length > shown.length && <div className="mt-2 text-center text-[11.5px] text-subtle">{tr('prep.more', { n: items.length - shown.length })}</div>}
    </Card>
  );
}

// ── Inter-hospital transfers ─────────────────────────────────────────────────

const TR_TONE: Record<TransferSnapshot['status'], Tone> = { requested: 'neutral', accepted: 'primary', patient_ready: 'primary', departed: 'primary', arrived: 'teal', ct_ready: 'success', scanned: 'success', cancelled: 'neutral' };
const TR_LABEL: Record<TransferSnapshot['status'], string> = { requested: 'Requested', accepted: 'Accepted', patient_ready: 'Patient ready', departed: 'En route', arrived: 'Arrived', ct_ready: 'CT-ready', scanned: 'Scanned', cancelled: 'Cancelled' };
const MILESTONE_ORDER: { key: TransferMilestoneKey; label: string }[] = [
  { key: 'requested', label: 'Requested' },
  { key: 'accepted', label: 'Accepted' },
  { key: 'patient_ready', label: 'Patient ready' },
  { key: 'departed', label: 'Departed' },
  { key: 'arrived', label: 'Arrived' },
  { key: 'ct_ready', label: 'CT-ready' },
  { key: 'cancelled', label: 'Cancelled' },
];

function TransferMap({ transfers, focus }: { transfers: TransferSnapshot[]; focus: TransferSnapshot }) {
  const pts: [number, number][] = transfers.flatMap((x) => [[x.referring.x, x.referring.y] as [number, number], [x.receiving.x, x.receiving.y] as [number, number], ...(x.route ?? [])]);
  const xs = pts.map((p) => p[0]);
  const ys = pts.map((p) => p[1]);
  const pad = 6;
  const minX = Math.min(...xs) - pad;
  const minY = Math.min(...ys) - pad;
  const w = Math.max(...xs) - minX + pad;
  const h = Math.max(...ys) - minY + pad;
  const d = (r: [number, number][]) => r.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(2)},${p[1].toFixed(2)}`).join(' ');
  const route = focus.route?.length ? focus.route : [[focus.referring.x, focus.referring.y], [focus.receiving.x, focus.receiving.y]] as [number, number][];
  const delayed = focus.traffic_delay_min > 0.5;
  const hospitals = new Map<string, { code: string; x: number; y: number; receiving: boolean }>();
  transfers.forEach((x) => {
    hospitals.set(x.referring.code, { code: x.referring.code, x: x.referring.x, y: x.referring.y, receiving: false });
    hospitals.set(x.receiving.code, { code: x.receiving.code, x: x.receiving.x, y: x.receiving.y, receiving: true });
  });
  const s = w / 100;
  return (
    <svg viewBox={`${minX} ${minY} ${w} ${h}`} className="h-full w-full" role="img" aria-label={`Simulated route ${focus.referring.code} to ${focus.receiving.code}, ${Math.round((focus.progress_km / Math.max(0.1, focus.distance_km)) * 100)}% complete`}>
      <rect x={minX} y={minY} width={w} height={h} rx={2 * s} fill="#F8FAFC" />
      {transfers
        .filter((x) => x.id !== focus.id && x.route?.length)
        .map((x) => (
          <path key={x.id} d={d(x.route!)} fill="none" stroke="#CBD5E1" strokeWidth={0.45 * s} strokeDasharray={`${s} ${1.2 * s}`} strokeLinecap="round" />
        ))}
      <path d={d(route)} fill="none" stroke={delayed ? '#F59E0B' : '#93C5FD'} strokeWidth={1.3 * s} strokeLinecap="round" strokeLinejoin="round" />
      {[...hospitals.values()].map((hp) =>
        hp.receiving ? (
          <g key={hp.code}>
            <rect x={hp.x - 2.4 * s} y={hp.y - 2.4 * s} width={4.8 * s} height={4.8 * s} rx={1.1 * s} fill="#DC2626" />
            <text x={hp.x} y={hp.y + 6 * s} textAnchor="middle" fontSize={2.6 * s} fontWeight={600} fill="#0F172A">
              {hp.code} · CT
            </text>
          </g>
        ) : (
          <g key={hp.code}>
            <circle cx={hp.x} cy={hp.y} r={(hp.code === focus.referring.code ? 1.6 : 1) * s} fill={hp.code === focus.referring.code ? '#0F172A' : '#94A3B8'} />
            <text x={hp.x} y={hp.y - 2.4 * s} textAnchor="middle" fontSize={2.4 * s} fontWeight={hp.code === focus.referring.code ? 600 : 500} fill={hp.code === focus.referring.code ? '#0F172A' : '#94A3B8'}>
              {hp.code}
            </text>
          </g>
        ),
      )}
      {focus.position && focus.status === 'departed' && (
        <g transform={`translate(${focus.position[0]} ${focus.position[1]})`}>
          <circle r={2.2 * s} fill={delayed ? '#D97706' : '#007AFF'} opacity="0.25">
            <animate attributeName="r" values={`${2.2 * s};${4.6 * s};${2.2 * s}`} dur="1.8s" repeatCount="indefinite" />
            <animate attributeName="opacity" values="0.35;0;0.35" dur="1.8s" repeatCount="indefinite" />
          </circle>
          <circle r={1.9 * s} fill={delayed ? '#D97706' : '#007AFF'} stroke="#fff" strokeWidth={0.7 * s} />
        </g>
      )}
    </svg>
  );
}

export function BackendTransferPanel({ snap, t }: { snap: Snapshot; t: number }) {
  const list = [...snap.transfers].sort((a, b) => Number(a.status === 'scanned' || a.status === 'cancelled') - Number(b.status === 'scanned' || b.status === 'cancelled') || a.id - b.id);
  const [sel, setSel] = useState<number | null>(null);
  const focus = list.find((x) => x.id === sel) ?? list.find((x) => x.status === 'departed') ?? list[0];
  if (!focus)
    return (
      <Card className="flex h-full flex-col p-5">
        <CardHeader icon={Ambulance} tone="primary" title="Inter-Hospital Transfers" thai="การส่งต่อผู้ป่วย" subtitle="No transfers today." right={<NewReferralButton />} />
      </Card>
    );
  const prog = focus.progress_km / Math.max(0.1, focus.distance_km);
  return (
    <Card className="flex h-full flex-col p-5">
      <CardHeader
        icon={Ambulance}
        tone="primary"
        title="Inter-Hospital Transfers"
        thai="การส่งต่อผู้ป่วย"
        subtitle="Simulated ambulance progress · live arrival and CT-ready estimates"
        right={<NewReferralButton />}
      />
      <div className="mt-3 flex flex-wrap gap-1.5" role="tablist" aria-label="Transfers">
        {list.map((x) => (
          <button
            key={x.id}
            type="button"
            role="tab"
            aria-selected={x.id === focus.id}
            onClick={() => setSel(x.id)}
            className={cn(
              'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11.5px] font-semibold ring-1 ring-inset transition-colors',
              x.id === focus.id
                ? 'bg-primary text-white ring-primary outline-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink'
                : 'bg-white text-ink-2 ring-black/[0.08] hover:bg-canvas',
            )}
          >
            {x.code}
            <span className={cn('text-[10.5px] font-medium', x.id === focus.id ? 'text-white' : 'text-muted')}>{TR_LABEL[x.status]}</span>
          </button>
        ))}
      </div>
      <div className="mt-3 grid flex-1 gap-4 md:grid-cols-5">
        <div className="h-[220px] overflow-hidden rounded-2xl ring-1 ring-black/[0.05] md:col-span-3 md:h-auto md:min-h-[240px]">
          <TransferMap transfers={list} focus={focus} />
        </div>
        <div className="space-y-3 md:col-span-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone={TR_TONE[focus.status]} icon={focus.status === 'departed' ? Navigation : Hospital}>
              {TR_LABEL[focus.status]}
            </Badge>
            <Badge tone={focus.urgency === 'urgent' ? 'danger' : 'warning'} title="Reported referral urgency from referring hospital (does not automatically set CT clinical priority)">
              referral: {focus.urgency.replace('_', '-')}
            </Badge>
            {focus.priority != null && focus.status !== 'scanned' && focus.status !== 'cancelled' && (
              <PriorityControl examId={focus.exam_id} pseudoId={focus.pseudo_id} priority={focus.priority} />
            )}
            {focus.traffic_delay_min > 0.5 && (
              <Badge tone="warning" icon={TrafficCone}>
                +{fixed(focus.traffic_delay_min, 0)} min traffic
              </Badge>
            )}
          </div>
          <div className="text-[12.5px] text-ink-2">
            <span className="font-mono font-semibold text-ink">{focus.pseudo_id}</span> · {examLabel(focus)} · from {focus.referring.code}
          </div>
          {focus.accepting_physician && (
            <div className="flex items-center gap-1.5 rounded-xl bg-primary/[0.05] px-2.5 py-1.5 text-[11.5px] text-ink-2 ring-1 ring-inset ring-primary/15">
              <Stethoscope className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden />
              <span>
                Accepted by <span className="font-semibold text-ink">{focus.accepting_physician}</span>
                {focus.acceptance_channel ? ` (${focus.acceptance_channel.replace('_', ' ')})` : ''}
              </span>
            </div>
          )}
          {focus.status === 'cancelled' && (
            <div className="rounded-xl bg-canvas px-2.5 py-1.5 text-[11.5px] text-ink-2 ring-1 ring-inset ring-black/[0.06]">
              Cancelled{focus.cancel_reason ? `: ${focus.cancel_reason}` : ''}
            </div>
          )}
          <div className="grid grid-cols-2 gap-2">
            <div className="rounded-xl bg-canvas px-3 py-2">
              <div className="text-[11px] text-muted">Arrival ETA</div>
              <div className="num text-[18px] font-semibold text-ink">{focus.arrived !== null ? clock(focus.arrived) : focus.eta !== null ? clock(focus.eta) : '—'}</div>
              <div className="num text-[10.5px] text-subtle">
                {focus.arrived !== null
                  ? 'arrived'
                  : focus.manual_eta != null
                    ? 'manual ETA'
                    : focus.eta_low !== null && focus.eta_high !== null
                      ? `${clock(focus.eta_low)}–${clock(focus.eta_high)}`
                      : 'not departed'}
              </div>
            </div>
            <div className="rounded-xl bg-canvas px-3 py-2">
              <div className="text-[11px] text-muted">Predicted CT-ready</div>
              <div className="num text-[18px] font-semibold text-ink">{focus.ct_ready !== null ? clock(focus.ct_ready) : focus.predicted_ct_ready !== null ? clock(focus.predicted_ct_ready) : '—'}</div>
              <div className="num text-[10.5px] text-subtle">{focus.predicted_ct_ready !== null && focus.ct_ready === null ? `in ${countdown(focus.predicted_ct_ready - t)}` : focus.ct_ready !== null ? 'ready' : ''}</div>
            </div>
          </div>
          {focus.status === 'departed' && (
            <div>
              <div className="num flex justify-between text-[11px] text-muted">
                <span>{fixed(focus.progress_km)} / {fixed(focus.distance_km)} km</span>
                <span>{focus.speed_kmh !== null ? `${fixed(focus.speed_kmh, 0)} km/h` : ''}</span>
              </div>
              <Progress value={prog} tone={focus.traffic_delay_min > 0.5 ? 'warning' : 'primary'} className="mt-1 h-1.5" label="Route progress" />
            </div>
          )}
          <ul className="space-y-1 text-[11.5px] text-ink-2">
            <li className="flex items-center gap-1.5">
              <ShieldCheck className={cn('h-3.5 w-3.5', focus.pre_registered ? 'text-success' : 'text-subtle')} aria-hidden /> {focus.pre_registered ? 'Pre-registered before arrival' : 'Not yet registered'}
            </li>
            <li className="flex items-center gap-1.5">
              <Siren className={cn('h-3.5 w-3.5', focus.buffer_reserved ? 'text-warning' : 'text-subtle')} aria-hidden /> {focus.buffer_reserved ? 'CT slot reserved for arrival' : 'No CT slot reserved yet'}
            </li>
          </ul>
          {focus.timestamps && Object.keys(focus.timestamps).length > 0 && (
            <div className="rounded-xl bg-canvas px-2.5 py-2 text-[11px] text-ink-2" aria-label="Milestone timestamps">
              <div className="mb-1 flex items-center justify-between text-[10.5px] font-semibold uppercase tracking-[0.05em] text-muted">
                <span>Milestone</span>
                <span>Happened · Recorded</span>
              </div>
              <ul className="space-y-0.5">
                {MILESTONE_ORDER.map(({ key, label }) => {
                  const ts = focus.timestamps?.[key];
                  if (!ts || ts.happened == null) return null;
                  const rec = ts.recorded ?? ts.happened;
                  const lag = ts.lag_min ?? 0;
                  return (
                    <li key={key} className="num flex items-baseline justify-between gap-2">
                      <span className="text-muted">{label}</span>
                      <span>
                        <span className="font-semibold text-ink">{clock(ts.happened)}</span>
                        <span className="text-subtle"> · rec {clock(rec)}</span>
                        {lag >= 1 && <span className="ml-1 text-amber-800">(+{fixed(lag, 0)}m)</span>}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {focus.fhir_service_request_id && (
            <details className="text-[11px] text-subtle">
              <summary className="cursor-pointer font-medium text-muted hover:text-ink">Details</summary>
              <div className="mt-1 space-y-0.5 pl-1">
                <div className="truncate font-mono" title="FHIR R4-shaped resources (mock adapter, not a certified integration)">
                  FHIR reference: ServiceRequest/{focus.fhir_service_request_id} · Task/{focus.fhir_task_id}
                </div>
                {focus.internal_prep_min != null && <div className="num">Estimated handover &amp; prep at Hospital B: {fixed(focus.internal_prep_min, 0)} min</div>}
                <div>Simulated ambulance feed · FHIR R4 mock adapter</div>
              </div>
            </details>
          )}
          <TransferActions tr={focus} nowMinute={snap.clock.minute} />
        </div>
      </div>
    </Card>
  );
}
