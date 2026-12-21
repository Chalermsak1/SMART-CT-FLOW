import { Accessibility, ArrowRightLeft, BedSingle, Biohazard, Check, ClipboardCheck, Footprints, HeartPulse, Loader, OctagonAlert, Scan, ScanLine, ShieldCheck, Sparkles, Syringe, TimerReset, UserRound, Wrench } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { ApiMobility, CurrentExam, DicomGatewayInfo, ExamBrief, MachineSnapshot, QueueItem } from '../../api/types';
import { CATEGORY_CLASS, LANE_LABEL, examLabel } from '../../lib/backendView';
import { CLASS_TONE, MOBILITY_LABEL, clock, cn, countdown, fixed, pct } from '../../lib/format';
import { Badge, Card, Progress, StatusDot } from '../layout/primitives';
import { MachineStatusControl } from './MachineStatusControl';
import { PriorityControl } from './PriorityControl';
import { RoomFreeControl, ScannerBadges, ScannerSourceControl } from './ScannerSourceControl';

const MOBILITY_ICON: Record<ApiMobility, LucideIcon> = { ambulatory: Footprints, wheelchair: Accessibility, stretcher: BedSingle, icu: HeartPulse };

type StepState = { label: string; icon: LucideIcon; start: number | null; end: number | null; state: 'done' | 'active' | 'pending' | 'bypass' };

function steps(e: ExamBrief | CurrentExam, t: number): StepState[] {
  const iv = e.tasks.find((k) => k.kind === 'iv_cannulation' && k.required);
  const pre = e.tasks.filter((k) => k.required && k.kind !== 'iv_cannulation');
  const preDone = pre.every((k) => k.status === 'done' || k.status === 'waived');
  const preEnd = pre.reduce<number | null>((a, k) => (k.completed !== null && (a === null || k.completed > a) ? k.completed : a), null);
  const cur = e as CurrentExam;
  const scanEnd = e.scan_end ?? (cur.predicted_scan_end ?? null);
  const roomReady = e.room_out ?? (cur.predicted_room_ready ?? null);
  const st = (done: boolean, active: boolean): StepState['state'] => (done ? 'done' : active ? 'active' : 'pending');
  return [
    { label: 'Pre-scan Check', icon: ClipboardCheck, start: e.arrived, end: preEnd, state: e.arrived === null ? 'pending' : st(preDone, !preDone) },
    iv
      ? { label: 'Prep Bay', icon: Syringe, start: iv.started, end: iv.completed, state: iv.status === 'done' ? 'done' : iv.status === 'in_progress' ? 'active' : 'pending' }
      : { label: 'Prep Bay', icon: Syringe, start: null, end: null, state: 'bypass' },
    { label: 'Room In & Positioning', icon: UserRound, start: e.room_in, end: e.scan_start, state: st(e.scan_start !== null, e.room_in !== null) },
    { label: 'Scan', icon: Scan, start: e.scan_start, end: scanEnd, state: st(e.scan_end !== null, e.scan_start !== null) },
    { label: 'Turnover', icon: TimerReset, start: e.scan_end, end: roomReady, state: st(e.room_out !== null || (e.scan_end !== null && roomReady !== null && t >= roomReady), e.scan_end !== null) },
  ];
}

export function BackendStepper({ exam, t }: { exam: ExamBrief | CurrentExam; t: number }) {
  const ss = steps(exam, t);
  return (
    <ol className="grid grid-cols-5 gap-1.5" aria-label="Operational stages">
      {ss.map((s, i) => {
        const Icon = s.icon;
        const done = s.state === 'done';
        const active = s.state === 'active';
        const progress = done ? 1 : active && s.start !== null && s.end !== null && s.end > s.start ? Math.min(1, Math.max(0, (t - s.start) / (s.end - s.start))) : active ? 0.5 : 0;
        return (
          <li key={s.label} className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span className={cn('grid h-6 w-6 shrink-0 place-items-center rounded-full transition-colors duration-300', done ? 'bg-success text-white' : active ? 'bg-primary text-white shadow-[0_0_0_4px_rgba(0,122,255,0.14)]' : 'bg-black/[0.06] text-subtle')}>
                {done ? <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden /> : active ? <Loader className="h-3.5 w-3.5 animate-spin [animation-duration:2.4s]" aria-hidden /> : <Icon className="h-3.5 w-3.5" aria-hidden />}
              </span>
              {i < ss.length - 1 && <span className={cn('h-[2px] flex-1 rounded-full', done ? 'bg-success/50' : 'bg-black/[0.07]')} aria-hidden />}
            </div>
            <div className={cn('mt-1.5 truncate text-[11.5px] font-medium leading-tight', active ? 'text-primary-strong' : done ? 'text-ink-2' : 'text-subtle')} title={s.label}>
              {s.label}
            </div>
            <div className="num mt-0.5 truncate text-[10.5px] text-subtle">
              {s.state === 'bypass' ? 'Not needed' : s.start !== null ? `${clock(s.start)}${s.end !== null ? `–${clock(s.end)}` : ''}` : '—'}
            </div>
            <Progress value={progress} tone={done ? 'success' : 'primary'} className="mt-1 h-1" label={`${s.label} progress`} />
            <span className="sr-only">{done ? 'complete' : active ? 'in progress' : 'pending'}</span>
          </li>
        );
      })}
    </ol>
  );
}

function ExamBadges({ e }: { e: ExamBrief }) {
  const MobIcon = MOBILITY_ICON[e.mobility];
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className={cn('rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold ring-1 ring-inset', CLASS_TONE[CATEGORY_CLASS[e.category]])}>{CATEGORY_CLASS[e.category]}</span>
      <Badge tone="neutral" icon={MobIcon}>
        {MOBILITY_LABEL[e.mobility]}
      </Badge>
      {e.contrast ? (
        <Badge tone="primary" icon={Syringe}>
          IV contrast
        </Badge>
      ) : (
        <Badge tone="neutral">Non-contrast</Badge>
      )}
      {e.isolation && (
        <Badge tone="warning" icon={Biohazard}>
          Isolation
        </Badge>
      )}
    </div>
  );
}

const PHASE_LABEL: Record<MachineSnapshot['phase'], string> = {
  idle: 'Idle — awaiting CT-ready patient',
  positioning: 'Room In & Positioning',
  scanning: 'Scanning',
  turnover: 'Room Turnover',
  down: 'Out of service',
};

function QueueRow({ q, t }: { q: QueueItem; t: number }) {
  const ready = q.status === 'ready' || (q.ready !== null && q.ready <= t);
  return (
    <li className={cn('flex flex-wrap items-center gap-2 rounded-lg px-2 py-1.5 text-[12px]', q.is_emergency ? 'bg-red-50/70' : 'odd:bg-canvas/70')}>
      <span className="num w-5 shrink-0 text-right font-semibold text-subtle">{q.position}</span>
      <span className="font-mono font-semibold text-ink">{q.pseudo_id}</span>
      <span className={cn('rounded px-1 py-px text-[9.5px] font-semibold ring-1 ring-inset', CLASS_TONE[CATEGORY_CLASS[q.category]])}>{CATEGORY_CLASS[q.category]}</span>
      <span className="truncate text-ink-2">{examLabel(q)}</span>
      {q.lane_assist && <Badge tone="teal">moved from other room</Badge>}
      {!q.is_emergency && <PriorityControl examId={q.exam_id} pseudoId={q.pseudo_id} priority={q.priority} />}
      <span className="num ml-auto shrink-0 text-muted" title={`Likely room time ${fixed(q.est_p50)} min (almost surely under ${fixed(q.est_p90)} min)`}>
        {ready ? <span className="font-medium text-success">ready</span> : q.arrived === null ? 'not arrived' : 'in prep'} · start ~{q.projected_start !== null ? clock(q.projected_start) : '—'} · {fixed(q.est_p50, 0)}–{fixed(q.est_p90, 0)} min
      </span>
    </li>
  );
}

export function BackendMachineCard({ m, queue, utilization, t, dicom }: { m: MachineSnapshot; queue: QueueItem[]; utilization: number; t: number; dicom?: DicomGatewayInfo }) {
  const cur = m.current;
  const isEmergency = !!cur?.is_emergency;
  const down = m.status !== 'available';
  const statusTone = down ? 'danger' : m.phase === 'idle' ? 'neutral' : m.phase === 'turnover' ? 'success' : 'primary';
  const target = cur ? (m.phase === 'turnover' ? cur.predicted_room_ready : cur.predicted_scan_end) : null;
  const waiting = queue.filter((q) => q.queue_status === 'waiting' || q.queue_status === 'called');
  const scannerDriven = m.scanner?.progress_source === 'modality';
  return (
    <Card className={cn('flex flex-col p-5 transition-shadow duration-300', isEmergency && 'ring-2 ring-danger/50', down && 'ring-2 ring-warning/50')} aria-label={`${m.id} status`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <span className={cn('grid h-11 w-11 shrink-0 place-items-center rounded-2xl text-white', m.lane === 'fast_track' ? 'bg-gradient-to-br from-sky-500 to-primary' : 'bg-gradient-to-br from-cyan-500 to-teal')}>
            <ScanLine className="h-5 w-5" aria-hidden />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <h2 className="whitespace-nowrap text-[17px] font-semibold tracking-[-0.015em] text-ink">{m.id}</h2>
              <span className="text-[13px] font-medium text-ink-2">{LANE_LABEL[m.lane]}</span>
            </div>
            <div className="truncate text-[12px] text-muted">{m.name}</div>
          </div>
        </div>
        {down ? (
          <Badge tone="danger" icon={Wrench} className="shrink-0">
            {m.status === 'maintenance' ? 'Maintenance' : 'Down'}
          </Badge>
        ) : (
          <Badge tone="teal" icon={Sparkles} className="shrink-0" title="Eligible waiting patients can move between CT rooms when approved">
            Can share queue
          </Badge>
        )}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <StatusDot tone={statusTone === 'neutral' ? 'neutral' : statusTone === 'danger' ? 'danger' : 'success'} pulse={m.phase !== 'idle'} />
        <span className="text-[13px] font-semibold text-ink">{down ? `Out of service${m.down_reason ? ` — ${m.down_reason}` : ''}` : scannerDriven && m.phase === 'idle' ? `Idle — waiting for ${m.scanner?.ae_title} to start a scan` : PHASE_LABEL[m.phase]}</span>
        {isEmergency && <Badge tone="danger">EMERGENCY</Badge>}
        {cur?.rerouted && (
          <Badge tone="teal" icon={ArrowRightLeft}>
            Re-routed
          </Badge>
        )}
        {!m.staff_ready && <Badge tone="warning">Staff not ready</Badge>}
        <ScannerBadges m={m} dicom={dicom} />
      </div>
      <MachineStatusControl m={m} />
      <ScannerSourceControl m={m} dicom={dicom} />
      <RoomFreeControl m={m} />

      <div className={cn('mt-3 rounded-2xl p-4', cur ? (isEmergency ? 'bg-red-50/70' : 'bg-canvas') : 'bg-canvas/60')}>
        {cur ? (
          <div className="flex flex-wrap items-start justify-between gap-3 sm:flex-nowrap sm:gap-4">
            <div className="min-w-0">
              <div className="eyebrow">Current patient</div>
              <div className="mt-1 flex items-baseline gap-2">
                <span className="font-mono text-[18px] font-semibold tracking-tight text-ink">{cur.pseudo_id}</span>
                <span className="font-mono text-[11.5px] text-subtle">{cur.accession}</span>
              </div>
              <div className="mt-0.5 text-[13.5px] font-medium text-ink-2">{cur.protocol_label}</div>
              <div className="mt-2">
                <ExamBadges e={cur} />
              </div>
            </div>
            <div className="shrink-0 text-right">
              <div className="num text-[30px] font-semibold leading-none tracking-[-0.02em] text-ink">{target !== null ? countdown(target - t) : '--:--'}</div>
              <div className="mt-1 text-[11.5px] text-muted">{m.phase === 'turnover' ? 'likely until room ready' : 'likely until scan complete'}</div>
              <div className="num mt-2 text-[12px] text-ink-2">
                Scan done <span className="font-semibold">~{clock(cur.scan_end ?? cur.predicted_scan_end)}</span>
              </div>
              <div className="num text-[12px] text-ink-2">
                Room ready likely by <span className="font-semibold">{clock(cur.predicted_room_ready)}</span>
                <span className="block text-[11px] text-muted">almost surely by {clock(cur.predicted_room_ready_p90)}</span>
              </div>
            </div>
          </div>
        ) : (
          <div className="flex items-center gap-3 py-2">
            {down ? <OctagonAlert className="h-5 w-5 text-warning" aria-hidden /> : <ShieldCheck className="h-5 w-5 text-subtle" aria-hidden />}
            <div>
              <div className="text-[13.5px] font-semibold text-ink">{down ? 'Scanner unavailable' : 'Room clean and ready'}</div>
              <div className="text-[12px] text-muted">
                {down
                  ? `Expected back ${m.down_until !== null ? clock(m.down_until) : 'when restored by staff'} — unstarted patients need an approved re-plan.`
                  : scannerDriven
                    ? `The next scan starts when ${m.scanner?.ae_title} reports it (DICOM MPPS).`
                    : 'Next patient is called as soon as they are CT-ready.'}
              </div>
            </div>
          </div>
        )}
      </div>

      {cur && (
        <div className="mt-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
            <span className="eyebrow">Operational stages</span>
            <span className="num text-[11px] text-subtle">Likely room time {fixed(cur.est_p50)} min (almost surely under {fixed(cur.est_p90)} min)</span>
          </div>
          <BackendStepper exam={cur} t={t} />
        </div>
      )}

      <div className="mt-4 border-t border-black/[0.06] pt-3.5">
        <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
          <span className="eyebrow">{scannerDriven ? `Queue · approved schedule · ${m.scanner?.ae_title} worklist` : 'Queue · approved schedule'}</span>
          <span className="num text-[11px] text-subtle">{waiting.length} waiting · likely free by {clock(m.available_at)}, almost surely by {clock(m.available_p90)}</span>
        </div>
        <ul className="mt-2 space-y-px">
          {waiting.length === 0 && <li className="py-3 text-center text-[12.5px] text-muted">No further patients assigned.</li>}
          {waiting.slice(0, 5).map((q) => (
            <QueueRow key={q.exam_id} q={q} t={t} />
          ))}
        </ul>
        {waiting.length > 5 && <div className="mt-1 text-center text-[11px] text-subtle">+ {waiting.length - 5} more</div>}
      </div>

      <div className="mt-3 flex flex-wrap items-end justify-between gap-3">
        <details className="text-[11px] text-subtle">
          <summary className="cursor-pointer font-medium text-muted hover:text-ink">Details</summary>
          <div className="num mt-1 space-y-0.5 pl-1">
            <div>
              Room free: P50 {clock(m.available_at)} / P90 {clock(m.available_p90)}
              {cur ? ` · current exam P50 ${fixed(cur.est_p50)} / P90 ${fixed(cur.est_p90)} min` : ''}
            </div>
            <div>
              Queue sharing (dynamic lane assist) enabled · {m.icu_capable ? 'ICU capable' : 'Standard mobility'}
              {m.scanner?.ae_title ? ` · DICOM AE ${m.scanner.ae_title}` : ''}
            </div>
          </div>
        </details>
        <div className="ml-auto flex gap-4 text-right">
          <div>
            <div className="num text-[15px] font-semibold text-ink">{m.completed_today}</div>
            <div className="text-[10.5px] text-muted">scanned</div>
          </div>
          <div>
            <div className="num text-[15px] font-semibold text-ink">{m.overflow_in}</div>
            <div className="text-[10.5px] text-muted">moved here</div>
          </div>
          <div>
            <div className="num text-[15px] font-semibold text-ink">{pct(utilization)}</div>
            <div className="text-[10.5px] text-muted">utilization</div>
          </div>
        </div>
      </div>
    </Card>
  );
}
