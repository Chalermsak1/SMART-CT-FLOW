import { Accessibility, ArrowRightLeft, BedSingle, Biohazard, Check, ClipboardCheck, Footprints, HeartPulse, Loader, Scan, ScanLine, ShieldCheck, Sparkles, Syringe, TimerReset, UserRound } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { MACHINES, PROTOCOLS, protocolLabel } from '../../data/simulation';
import type { MachineLiveState } from '../../data/simulation';
import { CLASS_TONE, MOBILITY_LABEL, clock, cn, countdown, pct } from '../../lib/format';
import type { Mobility, Patient, PatientRecord } from '../../types';
import { Badge, Card, Progress, StatusDot } from '../layout/primitives';

const MOBILITY_ICON: Record<Mobility, LucideIcon> = { ambulatory: Footprints, wheelchair: Accessibility, stretcher: BedSingle, icu: HeartPulse };

const STEPS: { key: string; label: string; icon: LucideIcon; start: (r: PatientRecord) => number; end: (r: PatientRecord) => number }[] = [
  { key: 'prescan', label: 'Pre-scan Check', icon: ClipboardCheck, start: (r) => r.arrival, end: (r) => r.checkEnd },
  { key: 'prep', label: 'Prep Bay', icon: Syringe, start: (r) => r.checkEnd, end: (r) => r.prepEnd },
  { key: 'positioning', label: 'Room In & Positioning', icon: UserRound, start: (r) => r.roomIn, end: (r) => r.scanStart },
  { key: 'scan', label: 'Scan', icon: Scan, start: (r) => r.scanStart, end: (r) => r.scanEnd },
  { key: 'turnover', label: 'Turnover', icon: TimerReset, start: (r) => r.scanEnd, end: (r) => r.turnoverEnd },
];

export function StageStepper({ record, t }: { record: PatientRecord; t: number }) {
  return (
    <ol className="grid grid-cols-5 gap-1.5" aria-label="Operational stages">
      {STEPS.map((s, i) => {
        const start = s.start(record);
        const end = s.end(record);
        const known = Number.isFinite(start) && Number.isFinite(end);
        const bypass = known && end - start < 0.05;
        const done = known && t >= end;
        const active = known && t >= start && t < end;
        const progress = active ? (t - start) / Math.max(0.01, end - start) : done ? 1 : 0;
        const Icon = s.icon;
        return (
          <li key={s.key} className="min-w-0">
            <div className="flex items-center gap-1.5">
              <span
                className={cn(
                  'grid h-6 w-6 shrink-0 place-items-center rounded-full transition-colors duration-300',
                  done ? 'bg-success text-white' : active ? 'bg-primary text-white shadow-[0_0_0_4px_rgba(0,122,255,0.14)]' : 'bg-black/[0.06] text-subtle',
                )}
              >
                {done ? <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden /> : active ? <Loader className="h-3.5 w-3.5 animate-spin [animation-duration:2.4s]" aria-hidden /> : <Icon className="h-3.5 w-3.5" aria-hidden />}
              </span>
              {i < STEPS.length - 1 && <span className={cn('h-[2px] flex-1 rounded-full', done ? 'bg-success/50' : 'bg-black/[0.07]')} aria-hidden />}
            </div>
            <div className={cn('mt-1.5 truncate text-[11.5px] font-medium leading-tight', active ? 'text-primary-strong' : done ? 'text-ink-2' : 'text-subtle')} title={s.label}>
              {s.label}
            </div>
            <div className="num mt-0.5 truncate text-[10.5px] text-subtle">
              {!known ? '—' : bypass ? (s.key === 'prep' ? 'Not needed' : 'Bypassed') : `${clock(start)}–${clock(end)}`}
            </div>
            <Progress value={progress} tone={done ? 'success' : 'primary'} className="mt-1 h-1" label={`${s.label} progress`} />
            <span className="sr-only">{done ? 'complete' : active ? 'in progress' : 'pending'}</span>
          </li>
        );
      })}
    </ol>
  );
}

function PatientLine({ record, patient }: { record: PatientRecord; patient: Patient | undefined }) {
  const MobIcon = MOBILITY_ICON[record.mobility];
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className={cn('rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold ring-1 ring-inset', CLASS_TONE[record.patientClass])}>{record.patientClass}</span>
      <Badge tone="neutral" icon={MobIcon}>
        {MOBILITY_LABEL[record.mobility]}
      </Badge>
      {record.contrast ? (
        <Badge tone="primary" icon={Syringe}>
          IV contrast{patient?.egfr ? ` · eGFR ${patient.egfr}` : ''}
        </Badge>
      ) : (
        <Badge tone="neutral">Non-contrast</Badge>
      )}
      {record.isolation && (
        <Badge tone="warning" icon={Biohazard}>
          Isolation
        </Badge>
      )}
    </div>
  );
}

export function MachineCard({ state, patients, t }: { state: MachineLiveState; patients: Map<string, Patient>; t: number }) {
  const m = MACHINES[state.machine];
  const cur = state.current;
  const focus = cur ?? state.next;
  const isEmergency = cur?.patientClass === 'Emergency';
  const statusLabel =
    state.stage === 'idle' ? (state.hold ? 'Holding — reserved capacity' : 'Idle — awaiting CT-ready patient') : state.stage === 'positioning' ? 'Room In & Positioning' : state.stage === 'scan' ? 'Scanning' : 'Room Turnover';
  const statusTone = state.stage === 'idle' ? (state.hold ? 'warning' : 'neutral') : state.stage === 'scan' ? 'primary' : state.stage === 'turnover' ? 'success' : 'primary';
  const countdownLabel = state.stage === 'turnover' ? 'until room ready' : 'until scan complete';
  const countdownTarget = cur ? (state.stage === 'turnover' ? cur.turnoverEnd : cur.scanEnd) : null;

  return (
    <Card className={cn('flex flex-col p-5 transition-shadow duration-300', isEmergency && 'ring-2 ring-danger/50')} aria-label={`${m.name} status`}>
      {/* header */}
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <span className={cn('grid h-11 w-11 shrink-0 place-items-center rounded-2xl text-white', state.machine === 'CT-1' ? 'bg-gradient-to-br from-sky-500 to-primary' : 'bg-gradient-to-br from-cyan-500 to-teal')}>
            <ScanLine className="h-5 w-5" aria-hidden />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-baseline gap-x-2">
              <h2 className="whitespace-nowrap text-[17px] font-semibold tracking-[-0.015em] text-ink">{m.name}</h2>
              <span className="text-[13px] font-medium text-ink-2">{m.lane}</span>
            </div>
            <div className="thai text-[12px] text-muted">{m.thaiLane}</div>
          </div>
        </div>
        <Badge tone="teal" icon={Sparkles} className="shrink-0" title={`Can accept eligible overflow from ${m.acceptsOverflowFrom}`}>
          Dynamic Assist Enabled
        </Badge>
      </div>

      {/* status */}
      <div className="mt-4 flex items-center gap-2">
        <StatusDot tone={statusTone === 'neutral' ? 'neutral' : statusTone === 'warning' ? 'warning' : 'success'} pulse={state.stage !== 'idle'} />
        <span className="text-[13px] font-semibold text-ink">{statusLabel}</span>
        {isEmergency && <Badge tone="danger">EMERGENCY</Badge>}
        {cur?.rerouted && (
          <Badge tone="teal" icon={ArrowRightLeft}>
            Overflow from {cur.plannedMachine}
          </Badge>
        )}
      </div>

      {/* current patient */}
      <div className={cn('mt-3 rounded-2xl p-4', cur ? (isEmergency ? 'bg-red-50/70' : 'bg-canvas') : 'bg-canvas/60')}>
        {cur ? (
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <div className="eyebrow">Current patient</div>
              <div className="mt-1 flex items-baseline gap-2">
                <span className="font-mono text-[18px] font-semibold tracking-tight text-ink">{cur.patientId}</span>
                {cur.emergencyId && <span className="text-[12px] font-semibold text-danger">{cur.emergencyId}</span>}
              </div>
              <div className="mt-0.5 text-[13.5px] font-medium text-ink-2">{protocolLabel(cur)}</div>
              <div className="mt-2">
                <PatientLine record={cur} patient={patients.get(cur.patientId)} />
              </div>
            </div>
            <div className="shrink-0 text-right">
              <div className="num text-[30px] font-semibold leading-none tracking-[-0.02em] text-ink">{countdownTarget !== null ? countdown(countdownTarget - t) : '--:--'}</div>
              <div className="mt-1 text-[11.5px] text-muted">{countdownLabel}</div>
              <div className="num mt-2 text-[12px] text-ink-2">
                Scan done <span className="font-semibold">{clock(cur.scanEnd)}</span>
              </div>
              <div className="num text-[12px] text-ink-2">
                Room ready <span className="font-semibold">{clock(cur.turnoverEnd)}</span>
              </div>
            </div>
          </div>
        ) : (
          <div className="flex items-center gap-3 py-2">
            <ShieldCheck className={cn('h-5 w-5', state.hold ? 'text-warning' : 'text-subtle')} aria-hidden />
            <div>
              <div className="text-[13.5px] font-semibold text-ink">{state.hold ? state.hold.label : 'Room clean and ready'}</div>
              <div className="text-[12px] text-muted">
                {state.hold ? `Short exams only until ${clock(state.hold.end)} — emergency buffer is reserved capacity, not forced idle time.` : 'Next patient is dispatched as soon as they are CT-ready.'}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* stepper */}
      {focus && (
        <div className="mt-4">
          <div className="mb-2 flex items-center justify-between">
            <span className="eyebrow">{cur ? 'Operational stages' : `Next patient progress · ${focus.patientId}`}</span>
            <span className="num text-[11px] text-subtle">Room occupancy {(focus.turnoverEnd - focus.roomIn).toFixed(1)} min · scan {(focus.scanEnd - focus.scanStart).toFixed(1)} min</span>
          </div>
          <StageStepper record={focus} t={t} />
        </div>
      )}

      {/* next */}
      <div className="mt-4 flex items-center justify-between gap-3 border-t border-black/[0.06] pt-3.5">
        {state.next ? (
          <div className="min-w-0">
            <div className="eyebrow">Next in queue</div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[13px]">
              <span className="font-mono font-semibold text-ink">{state.next.patientId}</span>
              <span className="text-ink-2">{PROTOCOLS[state.next.protocol].shortName}{state.next.contrast ? ' +C' : ''}</span>
              <span className="text-muted">· {MOBILITY_LABEL[state.next.mobility]}</span>
              {state.next.rerouted && <Badge tone="teal">from {state.next.plannedMachine}</Badge>}
              {state.next.patientClass === 'Emergency' && <Badge tone="danger">{state.next.emergencyId}</Badge>}
              <span className="num text-muted">
                · {t >= state.next.prepEnd ? <span className="font-medium text-success">CT-ready</span> : <>ready ~{clock(state.next.prepEnd)}</>} · room-in ~{clock(state.next.roomIn)}
              </span>
            </div>
          </div>
        ) : (
          <div className="text-[12.5px] text-muted">No further patients assigned today.</div>
        )}
        <div className="flex shrink-0 gap-4 text-right">
          <div>
            <div className="num text-[15px] font-semibold text-ink">{state.completed}</div>
            <div className="text-[10.5px] text-muted">scanned</div>
          </div>
          <div>
            <div className="num text-[15px] font-semibold text-ink">{state.overflowIn}</div>
            <div className="text-[10.5px] text-muted">overflow in</div>
          </div>
          <div>
            <div className="num text-[15px] font-semibold text-ink">{pct(state.utilization)}</div>
            <div className="text-[10.5px] text-muted">utilization</div>
          </div>
        </div>
      </div>
    </Card>
  );
}
