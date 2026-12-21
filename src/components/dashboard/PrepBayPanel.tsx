import { Droplet, FlaskConical, Magnet, Syringe } from 'lucide-react';
import { PREP_BAY_COUNT, PROTOCOLS } from '../../data/simulation';
import type { PrepLiveItem } from '../../data/simulation';
import { CLASS_TONE, clock, cn } from '../../lib/format';
import { Badge, Card, CardHeader, Progress } from '../layout/primitives';
import type { Tone } from '../layout/primitives';

const PHASE_TONE: Record<PrepLiveItem['phase'], Tone> = {
  'Check-in & screening': 'neutral',
  'eGFR lab pending': 'pending',
  'Changing / metal removal': 'neutral',
  'Waiting for prep bay': 'warning',
  'IV cannulation': 'primary',
  'CT-ready': 'success',
};

export function PrepBayPanel({
  items,
  bays,
  t,
  roomMinutesSaved,
  waitingForBay,
}: {
  items: PrepLiveItem[];
  bays: ({ patientId: string; start: number; end: number } | null)[];
  t: number;
  roomMinutesSaved: number;
  waitingForBay: number;
}) {
  const shown = items.slice(0, 4);
  return (
    <Card className="flex h-full flex-col p-5">
      <CardHeader
        icon={Syringe}
        tone="teal"
        title="Pre-Scan Prep Bay"
        thai="เตรียมผู้ป่วยนอกห้อง CT"
        subtitle={<>IV, eGFR and metal removal run in parallel while the rooms scan. <span className="num font-medium text-ink-2">{roomMinutesSaved.toFixed(0)} room-min</span> moved out of CT rooms today.</>}
      />

      <div className="mt-4 grid grid-cols-3 gap-2">
        {Array.from({ length: PREP_BAY_COUNT }, (_, i) => {
          const b = bays[i];
          return (
            <div key={i} className={cn('rounded-xl px-3 py-2 ring-1 ring-inset transition-colors duration-300', b ? 'bg-primary/[0.05] ring-primary/20' : 'bg-canvas ring-black/[0.05]')}>
              <div className="flex items-center justify-between">
                <span className="text-[11.5px] font-semibold text-ink-2">Bay {i + 1}</span>
                <span className={cn('h-1.5 w-1.5 rounded-full', b ? 'bg-primary animate-pulse-soft' : 'bg-success')} aria-hidden />
              </div>
              <div className="mt-0.5 truncate font-mono text-[12px] text-ink">{b ? b.patientId : <span className="font-sans text-muted">Available</span>}</div>
              {b && <Progress value={(t - b.start) / (b.end - b.start)} className="mt-1.5 h-1" label={`Bay ${i + 1} progress`} />}
            </div>
          );
        })}
      </div>
      {waitingForBay > 0 && <div className="mt-2 text-[12px] font-medium text-warning">{waitingForBay} patient{waitingForBay > 1 ? 's' : ''} waiting for a free bay</div>}

      <div className="mt-4 flex items-center justify-between">
        <span className="eyebrow">Upcoming patients · sorted by predicted room-in</span>
        <span className="num text-[11.5px] text-subtle">{items.length} in department</span>
      </div>
      <ul className="mt-2 flex-1 space-y-2">
        {shown.length === 0 && <li className="rounded-xl bg-canvas px-3 py-6 text-center text-[13px] text-muted">No patients in preparation.</li>}
        {shown.map((it) => (
          <li key={it.record.patientId} className="rounded-xl border border-black/[0.05] bg-white px-3 py-2.5 transition-colors duration-200 hover:bg-canvas/60">
            <div className="flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <span className="font-mono text-[13px] font-semibold text-ink">{it.record.patientId}</span>
                <span className={cn('rounded-md px-1.5 py-px text-[10px] font-semibold ring-1 ring-inset', CLASS_TONE[it.record.patientClass])}>{it.record.patientClass}</span>
                <span className="truncate text-[12.5px] text-ink-2">
                  {PROTOCOLS[it.record.protocol].shortName}
                  {it.record.contrast ? ' +C' : ' NC'}
                </span>
              </div>
              <Badge tone={PHASE_TONE[it.phase]}>{it.phase}</Badge>
            </div>
            <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11.5px] sm:grid sm:grid-cols-3 sm:gap-2">
              <span className="flex min-w-0 items-center gap-1" title="IV line">
                <Droplet className="h-3.5 w-3.5 shrink-0 text-subtle" aria-hidden />
                <span className={cn('truncate', it.ivStatus.tone === 'done' ? 'text-success' : it.ivStatus.tone === 'progress' ? 'text-primary' : it.ivStatus.tone === 'pending' ? 'text-amber-700' : 'text-muted')}>
                  IV: {it.ivStatus.label.toLowerCase()}
                </span>
              </span>
              <span className="flex min-w-0 items-center gap-1" title="Kidney function (eGFR)">
                <FlaskConical className="h-3.5 w-3.5 shrink-0 text-subtle" aria-hidden />
                <span className={cn('num truncate', it.egfrStatus.tone === 'done' ? 'text-success' : it.egfrStatus.tone === 'progress' ? 'text-primary' : it.egfrStatus.tone === 'warn' ? 'text-amber-700' : 'text-muted')}>
                  eGFR: {it.egfrStatus.label.toLowerCase()}
                </span>
              </span>
              <span className="flex min-w-0 items-center gap-1" title="Gown & metal removal">
                <Magnet className="h-3.5 w-3.5 shrink-0 text-subtle" aria-hidden />
                <span className={cn('truncate', it.metalStatus.tone === 'done' ? 'text-success' : it.metalStatus.tone === 'progress' ? 'text-primary' : 'text-muted')}>
                  Metal check: {it.metalStatus.label.toLowerCase()}
                </span>
              </span>
            </div>
            <div className="mt-2 flex items-center gap-2.5">
              <Progress value={it.progress} tone={it.phase === 'CT-ready' ? 'success' : 'teal'} className="h-1.5" label={`${it.record.patientId} preparation progress`} />
              <span className="num shrink-0 text-[11.5px] text-muted">
                {it.phase === 'CT-ready' ? 'ready' : `ready ${clock(it.record.prepEnd)}`} · room-in ~{clock(it.record.roomIn)} · {it.record.machine}
              </span>
            </div>
          </li>
        ))}
      </ul>
      {items.length > shown.length && <div className="mt-2 text-center text-[11.5px] text-subtle">+ {items.length - shown.length} more in check-in / changing</div>}
    </Card>
  );
}
