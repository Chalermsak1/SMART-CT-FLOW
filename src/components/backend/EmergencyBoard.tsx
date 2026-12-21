import { Ambulance, CircleCheck, CircleDashed, CircleMinus, DoorOpen, FileText, Hospital, Loader, Siren, Target, Timer } from 'lucide-react';
import { useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { EmergencySnapshot, EmergencyTargets, ReadinessItem, ReadinessState, Snapshot } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import { EMERGENCY_LABEL } from '../../lib/backendView';
import { clock, cn, fixed } from '../../lib/format';
import { Badge, Button, Card, CardHeader } from '../layout/primitives';
import type { Tone } from '../layout/primitives';
import { useCase } from './caseContext';

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');
/** Lower-case a label mid-sentence, keeping acronyms ("IV line") intact. */
const lc = (s: string) => (s.length > 1 && s[1] === s[1].toUpperCase() && s[1] !== s[1].toLowerCase() ? s : s.charAt(0).toLowerCase() + s.slice(1));

const STATE: Record<ReadinessState, { text: string; tone: string; icon: typeof CircleCheck }> = {
  ready: { text: 'Ready', tone: 'text-success', icon: CircleCheck },
  done: { text: 'Done', tone: 'text-success', icon: CircleCheck },
  waived: { text: 'Waived', tone: 'text-amber-800', icon: CircleCheck },
  not_awaited: { text: 'Not awaited', tone: 'text-muted', icon: CircleMinus },
  not_needed: { text: 'Not needed', tone: 'text-muted', icon: CircleMinus },
  pending: { text: 'Pending', tone: 'text-amber-800', icon: CircleDashed },
  in_progress: { text: 'In progress', tone: 'text-primary', icon: Loader },
};

const OPEN: ReadinessState[] = ['pending', 'in_progress'];
const ACTIVE: EmergencySnapshot['status'][] = ['received', 'proposed', 'approved', 'rejected'];
const STATUS_TONE: Record<EmergencySnapshot['status'], Tone> = {
  received: 'warning',
  proposed: 'warning',
  approved: 'primary',
  rejected: 'neutral',
  in_scan: 'danger',
  completed: 'success',
  cancelled: 'neutral',
};
const STATUS_TEXT: Partial<Record<EmergencySnapshot['status'], string>> = { proposed: 'awaiting approval', approved: 'room held', in_scan: 'in scan', cancelled: 'stood down' };

/** The CT-readiness checklist; with `onAction`, open items get a "Done" (and, where allowed, "Waive") button. */
export function ReadinessList({
  items,
  className,
  onAction,
  canReport = false,
  canWaive = false,
  busy = false,
}: {
  items: ReadinessItem[];
  className?: string;
  onAction?: (item: ReadinessItem, action: 'done' | 'waive') => void;
  canReport?: boolean;
  canWaive?: boolean;
  busy?: boolean;
}) {
  const { t: T } = useT();
  return (
    <ul className={cn('grid gap-1.5 sm:grid-cols-2', className)}>
      {items.map((i) => {
        const st = STATE[i.state];
        const Icon = st.icon;
        const open = OPEN.includes(i.state) && i.kind !== 'team_briefed';
        const unconfirmed = i.state === 'pending' && !!i.note && i.note.toLowerCase().includes('not yet confirmed');
        return (
          <li key={i.kind} className="flex min-h-8 items-center gap-2 rounded-lg bg-white px-2.5 py-1.5 text-[12px] ring-1 ring-inset ring-black/[0.05]" title={i.note ?? undefined}>
            <Icon className={cn('h-3.5 w-3.5 shrink-0', st.tone, i.state === 'in_progress' && 'animate-spin')} aria-hidden />
            <span className="min-w-0 flex-1 truncate text-ink-2">{i.label}</span>
            <span className={cn('num shrink-0 font-semibold', st.tone)}>
              {unconfirmed ? 'Pending · not confirmed' : st.text}
              {i.est_min != null && OPEN.includes(i.state) ? ` · ~${fixed(i.est_min, 0)} min` : ''}
            </span>
            {open && onAction && canReport && (
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => onAction(i, 'done')} ariaLabel={`Report ${i.label} done`}>
                {T('eb.done')}
              </Button>
            )}
            {open && onAction && canWaive && i.can_waive && (
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => onAction(i, 'waive')} ariaLabel={`Waive ${i.label}`}>
                Waive
              </Button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** Today's emergencies against the department's own targets. */
export function TargetStrip({ t }: { t: EmergencyTargets }) {
  const cell = 'flex min-w-0 flex-col rounded-xl bg-canvas px-3 py-2';
  const tone = (met: number, n: number) => (n === 0 ? 'text-ink' : met === n ? 'text-success' : 'text-warning');
  return (
    <div className="grid grid-cols-2 gap-2 lg:grid-cols-4" aria-label="Emergency targets today">
      <div className={cell}>
        <span className="text-[11px] text-muted">Door-to-CT ≤ {fixed(t.door_to_ct_target_min, 0)} min</span>
        <span className={cn('num text-[17px] font-semibold', tone(t.door_to_ct_met, t.scanned))}>
          {t.scanned ? `${t.door_to_ct_met} / ${t.scanned} met` : 'none scanned yet'}
        </span>
        <span className="num text-[11px] text-subtle">median {t.median_door_to_ct_min != null ? `${fixed(t.median_door_to_ct_min)} min` : '—'}</span>
      </div>
      <div className={cell}>
        <span className="text-[11px] text-muted">CT within {fixed(t.ct_within_target_min, 0)} min of arrival</span>
        <span className={cn('num text-[17px] font-semibold', tone(t.ct_within_met, t.scanned))}>{t.scanned ? `${t.ct_within_met} / ${t.scanned} met` : '—'}</span>
        <span className="text-[11px] text-subtle">fast-track service indicator</span>
      </div>
      <div className={cell}>
        <span className="text-[11px] text-muted">Announced before arrival</span>
        <span className="num text-[17px] font-semibold text-ink">
          {t.prealerted} / {t.total}
        </span>
        <span className="text-[11px] text-subtle">{t.stood_down ? `${t.stood_down} stood down` : 'pre-alerts from 1669 or referrals'}</span>
      </div>
      <div className={cn(cell, t.at_risk.length > 0 && 'bg-amber-50 ring-1 ring-inset ring-amber-500/30')}>
        <span className="text-[11px] text-muted">Waiting, predicted over target</span>
        <span className={cn('num text-[17px] font-semibold', t.at_risk.length ? 'text-amber-800' : 'text-success')}>{t.at_risk.length ? t.at_risk.map((r) => r.code).join(', ') : 'none'}</span>
        <span className="num truncate text-[11px] text-subtle">{t.at_risk.length ? t.at_risk.map((r) => `${r.code} ~${fixed(r.predicted_door_to_ct, 0)} min`).join(' · ') : 'every waiting case is predicted on target'}</span>
      </div>
    </div>
  );
}

function SourceBadge({ e }: { e: EmergencySnapshot }) {
  const { t: T } = useT();
  if (!e.prealert) return <Badge icon={DoorOpen}>{T('eb.edDoor')}</Badge>;
  return e.source === 'referral' ? (
    <Badge tone="teal" icon={Hospital}>
      {T('eb.preReferral')}
    </Badge>
  ) : (
    <Badge tone="teal" icon={Ambulance}>
      {T('eb.preAmbulance')}
    </Badge>
  );
}

type Pending = { kind: 'waive'; item: ReadinessItem } | { kind: 'stand_down' } | null;

/** m:ss of a wait given in minutes. */
const mss = (min: number) => {
  const s = Math.max(0, Math.floor(min * 60 + 1e-6));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

/** A-01: how long the routing has waited for approval; past the department's time, any other approver is asked. */
function ApprovalWait({ since, t, limit }: { since: number; t: number; limit: number }) {
  const { t: T } = useT();
  const waited = Math.max(0, t - since);
  const over = waited >= limit;
  return (
    <div className={cn('mt-1.5 rounded-lg border px-2 py-1 text-[12px]', over ? 'border-red-200 bg-red-50 text-red-800' : 'border-transparent bg-canvas text-ink-2')}>
      <div className="flex items-center gap-1.5">
        <Timer className="h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="num">
          {T('eb.waiting', { time: mss(waited) })} · {over ? T('eb.waitOver', { min: limit }) : T('eb.waitRepeats', { min: limit })}
        </span>
      </div>
      {over && <p className="mt-0.5 font-semibold">{T('eb.secondApprover')}</p>}
    </div>
  );
}

function EmergencyRow({ e, t, target }: { e: EmergencySnapshot; t: number; target: number }) {
  const be = useBackend();
  const caseApi = useCase();
  const { t: T } = useT();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [ask, setAsk] = useState<Pending>(null);
  const [reason, setReason] = useState('');
  const active = ACTIVE.includes(e.status);
  const canCreate = be.can('emergency:create');
  const canReport = canCreate || be.can('prep:update');
  const canWaive = be.can('exams:priority');
  const notArrived = e.arrived == null && active;
  const eta = Math.max(0, e.door - t);
  const d2ct = e.actual_door_to_ct ?? e.predicted_door_to_ct;
  const over = d2ct != null && d2ct > target;

  const run = async (label: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await fn();
      toast.push({ tone: 'info', title: done });
      setAsk(null);
      setReason('');
      await be.refresh();
    } catch (err) {
      toast.push({ tone: 'warning', title: `${label} failed`, message: errText(err) });
    } finally {
      setBusy(false);
    }
  };

  const onAction = (item: ReadinessItem, action: 'done' | 'waive') => {
    if (action === 'waive') {
      setAsk({ kind: 'waive', item });
      return;
    }
    void run(`${item.label}`, () => api.emergencyReadiness(e.id, item.kind, 'done'), `${e.code}: ${lc(item.label)} reported done`);
  };

  const confirm = () => {
    if (!ask || reason.trim().length < 3) return;
    if (ask.kind === 'waive') void run('Waiver', () => api.emergencyReadiness(e.id, ask.item.kind, 'waive', reason.trim()), `${e.code}: ${lc(ask.item.label)} waived`);
    else void run('Stand-down', () => api.emergencyStandDown(e.id, reason.trim()), `${e.code} stood down — the room is no longer held`);
  };

  return (
    <li className={cn('rounded-xl border px-3 py-2.5', e.at_risk ? 'border-amber-500/40 bg-amber-50/40' : 'border-black/[0.05] bg-white')}>
      <div className="flex flex-wrap items-center gap-2">
        <Siren className="h-4 w-4 shrink-0 text-danger" aria-hidden />
        <span className="font-semibold text-ink">{e.code}</span>
        <span className="text-[12.5px] text-ink-2">{EMERGENCY_LABEL[e.type]}</span>
        <SourceBadge e={e} />
        <Badge tone={STATUS_TONE[e.status]}>{STATUS_TEXT[e.status] ?? e.status.replace('_', ' ')}</Badge>
        <span className="num ml-auto text-[12px] text-muted">
          {notArrived ? (
            <>
              ETA <span className="font-semibold text-ink">{clock(e.door)}</span> · in {fixed(eta, 0)} min
            </>
          ) : (
            <>at the door {clock(e.arrived ?? e.door)}</>
          )}
          {' · '}
          {e.machine_id ?? e.recommended_machine ?? '—'}
        </span>
      </div>
      <div className="num mt-1 text-[12px] text-muted">
        {e.status === 'cancelled' ? (
          <>Stood down: {e.stand_down_reason}</>
        ) : (
          <>
            Door-to-CT {e.actual_door_to_ct != null ? 'actual' : 'predicted'}{' '}
            <span className={cn('font-semibold', over ? 'text-warning' : 'text-success')}>{fixed(d2ct)} min</span> · target {fixed(target, 0)}
            {e.ed_readiness_min ? ` · ${fixed(e.ed_readiness_min, 0)} min of ED readiness work left` : ''}
            {e.at_risk && <Badge tone="warning" className="ml-2">over target</Badge>}
          </>
        )}
      </div>
      {e.status === 'proposed' && e.awaiting_since != null && <ApprovalWait since={e.awaiting_since} t={t} limit={e.approval_escalate_min ?? 3} />}
      {active && e.readiness && e.contrast !== false && <ReadinessList items={e.readiness} className="mt-2" onAction={onAction} canReport={canReport} canWaive={canWaive} busy={busy} />}
      {caseApi && be.can('clinical:read') && (
        <div className="mt-2">
          <Button size="sm" variant="ghost" icon={FileText} ariaLabel={T('case.openNamed', { code: e.code })} onClick={() => caseApi.openCase('emergency', e.id)}>
            {T('case.open')}
          </Button>
        </div>
      )}
      {active && canCreate && !ask && (
        <div className="mt-2 flex flex-wrap gap-2">
          {notArrived && (
            <>
              <Button size="sm" variant="secondary" icon={DoorOpen} disabled={busy} onClick={() => void run('Arrival', () => api.emergencyArrived(e.id), `${e.code} arrived — door-to-CT clock started`)}>
                {T('eb.arrived')}
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => void run('ETA update', () => api.emergencyEta(e.id, Math.max(1, eta) + 5), `${e.code} expected 5 min later`)}>
                ETA +5 min
              </Button>
            </>
          )}
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setAsk({ kind: 'stand_down' })}>
            Stand down
          </Button>
        </div>
      )}
      {ask && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <label className="flex min-w-0 flex-1 items-center gap-2 text-[12px] text-ink-2">
            <span className="shrink-0">{ask.kind === 'waive' ? `Reason for waiving ${lc(ask.item.label)}` : 'Reason for standing down'}</span>
            <input
              autoFocus
              value={reason}
              onChange={(ev) => setReason(ev.target.value)}
              onKeyDown={(ev) => ev.key === 'Enter' && confirm()}
              maxLength={200}
              className="h-8 min-w-0 flex-1 rounded-lg bg-white px-2 text-[12.5px] ring-1 ring-inset ring-black/10 outline-none focus:ring-2 focus:ring-primary/40"
              placeholder={ask.kind === 'waive' ? 'e.g. unstable patient, scan without waiting' : 'e.g. diverted to the stroke centre'}
            />
          </label>
          <Button size="sm" variant={ask.kind === 'waive' ? 'secondary' : 'danger'} disabled={busy || reason.trim().length < 3} onClick={confirm}>
            {ask.kind === 'waive' ? T('eb.waive') : T('eb.standDown')}
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => (setAsk(null), setReason(''))}>
            {T('common.cancel')}
          </Button>
        </div>
      )}
    </li>
  );
}

export function EmergencyBoard({ snap, t }: { snap: Snapshot; t: number }) {
  const { t: T } = useT();
  const targets = snap.kpis.targets;
  const target = targets?.door_to_ct_target_min ?? 25;
  const ems = snap.emergencies;
  const live = ems.filter((e) => ACTIVE.includes(e.status) || e.status === 'in_scan').sort((a, b) => a.door - b.door);
  const done = ems.filter((e) => e.status === 'completed' || e.status === 'cancelled').slice(-3).reverse();
  return (
    <Card className="p-5">
      <CardHeader
        icon={Target}
        tone="danger"
        title="Emergency board"
        thai="ผู้ป่วยฉุกเฉินและเป้าหมาย"
        subtitle={T('eb.subtitle')}
      />
      {targets && <TargetStrip t={targets} />}
      <ul className="mt-3 space-y-2">
        {live.length === 0 && <li className="rounded-xl bg-canvas px-3 py-4 text-center text-[12.5px] text-muted">{T('eb.none')}</li>}
        {live.map((e) => (
          <EmergencyRow key={e.id} e={e} t={t} target={target} />
        ))}
      </ul>
      {done.length > 0 && (
        <>
          <div className="mt-3 eyebrow">{T('eb.earlier')}</div>
          <ul className="mt-1.5 space-y-1">
            {done.map((e) => (
              <li key={e.id} className="num flex flex-wrap items-center gap-2 rounded-lg px-2 py-1 text-[12px] odd:bg-canvas/70">
                <span className="font-semibold text-ink">{e.code}</span>
                <span className="text-ink-2">{EMERGENCY_LABEL[e.type]}</span>
                {e.prealert && <Badge tone="teal">pre-alert</Badge>}
                <span className="ml-auto text-muted">
                  {e.status === 'cancelled' ? 'stood down' : `door-to-CT ${fixed(e.actual_door_to_ct)} min${e.actual_door_to_ct != null ? (e.actual_door_to_ct <= target ? ' · on target' : ' · over target') : ''}`}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}
