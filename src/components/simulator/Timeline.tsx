import { GanttChart } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import type { MouseEvent as ReactMouseEvent } from 'react';
import { MACHINE_IDS, PREP_BAY_COUNT, SERVICE_WINDOW_END, TIMELINE_END, TIMELINE_START, protocolLabel } from '../../data/simulation';
import { clock, cn } from '../../lib/format';
import type { ComparisonResult, MachineSegment, ScenarioId } from '../../types';
import { Card, CardHeader, Segmented } from '../layout/primitives';

const SEG_COLOR: Record<MachineSegment['kind'], string> = {
  'inroom-prep': 'bg-violet-400',
  positioning: 'bg-sky-300',
  scan: 'bg-primary',
  turnover: 'bg-slate-300',
};

const HATCH = 'repeating-linear-gradient(135deg, rgba(0,0,0,0.035) 0 4px, transparent 4px 8px)';

interface Tip {
  x: number;
  y: number;
  maxX: number;
  title: string;
  lines: string[];
}

export function Timeline({ comparison, playhead, complete }: { comparison: ComparisonResult; playhead: number; complete: boolean }) {
  const [scenario, setScenario] = useState<ScenarioId>('smart');
  const [tip, setTip] = useState<Tip | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const res = scenario === 'smart' ? comparison.smart : comparison.traditional;
  const recById = useMemo(() => new Map(res.records.map((r) => [r.patientId, r])), [res]);

  const end = Math.max(TIMELINE_END, Math.ceil(Math.max(comparison.traditional.kpis.dayEnd, comparison.smart.kpis.dayEnd) / 60) * 60);
  const start = TIMELINE_START;
  const span = end - start;
  const cut = complete ? Infinity : playhead;
  const x = (tm: number) => `${((Math.max(start, Math.min(end, tm)) - start) / span) * 100}%`;
  const w = (a: number, b: number) => `${(Math.max(0, Math.min(end, b) - Math.max(start, a)) / span) * 100}%`;
  const hours: number[] = [];
  for (let h = start; h <= end; h += 60) hours.push(h);

  const showBays = scenario === 'smart' && res.config.prepBay;
  const rows: { id: string; label: string; sub: string }[] = [
    { id: 'CT-1', label: 'CT-1', sub: 'Fast-Track' },
    { id: 'CT-2', label: 'CT-2', sub: 'Complex' },
    ...(showBays ? Array.from({ length: PREP_BAY_COUNT }, (_, i) => ({ id: `bay-${i + 1}`, label: `Prep Bay ${i + 1}`, sub: 'IV / prep' })) : []),
    { id: 'arrivals', label: 'Arrivals', sub: 'ER · transfer' },
  ];

  const show = (e: ReactMouseEvent, title: string, lines: string[]) => {
    const r = boxRef.current?.getBoundingClientRect();
    if (!r) return;
    setTip({ x: e.clientX - r.left, y: e.clientY - r.top, maxX: r.width - 290, title, lines });
  };

  const busyIn = (m: string) => res.segments.filter((s) => s.machine === m).reduce((a, s) => a + (s.end - s.start), 0);
  const firstStart = res.kpis.firstStart;
  const idle = (m: string) => Math.max(0, res.kpis.dayEnd - Math.max(firstStart, start) - busyIn(m));
  const holds = res.reservations.filter((r) => !r.planned);

  return (
    <Card className="p-5">
      <CardHeader
        icon={GanttChart}
        title="Operating Timeline"
        thai="ไทม์ไลน์การใช้เครื่อง"
        subtitle="Both scanners, preparation, reserved buffers, idle periods and transfer / emergency arrivals. Hover any block for details."
        right={
          <Segmented
            label="Timeline scenario"
            value={scenario}
            onChange={(v) => {
              setScenario(v);
              setTip(null);
            }}
            options={[
              { value: 'traditional', label: 'A · Traditional' },
              { value: 'smart', label: 'B · Smart' },
            ]}
          />
        }
      />

      <div className="num mt-3 flex flex-wrap gap-x-5 gap-y-1 text-[12px] text-muted">
        <span>
          Last room ready <span className="font-semibold text-ink">{clock(res.kpis.dayEnd)}</span>
        </span>
        <span>
          Idle in span <span className="font-semibold text-ink">CT-1 {idle('CT-1').toFixed(0)} min · CT-2 {idle('CT-2').toFixed(0)} min</span>
        </span>
        <span>
          Lane re-routes <span className="font-semibold text-ink">{res.kpis.reroutedCount}</span>
        </span>
        <span>
          Reserved-capacity holds <span className="font-semibold text-ink">{holds.length} ({holds.reduce((a, h) => a + h.end - h.start, 0).toFixed(0)} min)</span>
        </span>
        <span>
          In-room IV <span className="font-semibold text-ink">{res.records.reduce((a, r) => a + r.inRoomPrepMin, 0).toFixed(0)} min</span>
        </span>
      </div>

      <div ref={boxRef} className="relative mt-4 select-none" onMouseLeave={() => setTip(null)}>
        {/* hour axis */}
        <div className="ml-[104px] flex h-5 items-end">
          <div className="relative h-full flex-1">
            {hours.map((h) => (
              <span key={h} className="num absolute -translate-x-1/2 text-[10.5px] text-subtle" style={{ left: x(h) }}>
                {clock(h)}
              </span>
            ))}
          </div>
        </div>

        <div className="relative mt-1">
          {/* grid & overtime overlay */}
          <div className="pointer-events-none absolute inset-y-0 left-[104px] right-0">
            {hours.map((h) => (
              <span key={h} className="absolute inset-y-0 w-px bg-black/[0.05]" style={{ left: x(h) }} />
            ))}
            {end > SERVICE_WINDOW_END && (
              <div className="absolute inset-y-0 border-l border-dashed border-warning/60 bg-warning/[0.05]" style={{ left: x(SERVICE_WINDOW_END), right: 0 }}>
                <span className="absolute -top-0.5 left-1 text-[10px] font-semibold uppercase tracking-wide text-amber-700">Overtime</span>
              </div>
            )}
            {!complete && (
              <div className="absolute inset-y-[-8px] z-20 w-[2px] rounded-full bg-ink" style={{ left: x(playhead) }}>
                <span className="num absolute -top-5 left-1/2 -translate-x-1/2 rounded-md bg-ink px-1.5 py-0.5 text-[10px] font-semibold text-white">{clock(playhead)}</span>
              </div>
            )}
          </div>

          <div className="space-y-1.5">
            {rows.map((row) => (
              <div key={row.id} className="flex items-center gap-2">
                <div className="w-[96px] shrink-0 pr-1 text-right">
                  <div className="text-[12px] font-semibold leading-tight text-ink-2">{row.label}</div>
                  <div className="text-[10px] leading-tight text-subtle">{row.sub}</div>
                </div>
                <div className={cn('relative flex-1 overflow-hidden rounded-lg', row.id === 'arrivals' ? 'h-7 bg-canvas' : 'h-9')} style={row.id === 'arrivals' ? undefined : { backgroundImage: HATCH, backgroundColor: '#F8F9FB' }}>
                  {/* planned buffers */}
                  {MACHINE_IDS.includes(row.id as 'CT-1') &&
                    res.reservations
                      .filter((b) => b.planned && b.machine === row.id && b.start < cut)
                      .map((b, i) => (
                        <div
                          key={`b${i}`}
                          className={cn('absolute inset-y-0.5 rounded-md border-[1.5px] border-dashed', b.kind === 'emergency-buffer' ? 'border-danger/60 bg-danger/[0.04]' : 'border-teal/70 bg-teal/[0.05]')}
                          style={{ left: x(b.start), width: w(b.start, b.end) }}
                          onMouseMove={(e) => show(e, b.label, [`Planned ${clock(b.start)}–${clock(b.end)}`, 'Reserved capacity — usable by ready patients if no case arrives'])}
                        />
                      ))}
                  {/* machine segments */}
                  {MACHINE_IDS.includes(row.id as 'CT-1') &&
                    res.segments
                      .filter((s) => s.machine === row.id && s.start < cut)
                      .map((s, i) => {
                        const r = recById.get(s.patientId);
                        const color = s.kind === 'scan' && s.patientClass === 'Emergency' ? 'bg-danger' : s.kind === 'scan' && s.patientClass === 'Transfer' ? 'bg-teal' : SEG_COLOR[s.kind];
                        return (
                          <div
                            key={i}
                            className={cn('absolute inset-y-1 rounded-[3px] transition-opacity duration-150 hover:opacity-80', color)}
                            style={{ left: x(s.start), width: w(s.start, Math.min(s.end, cut)) }}
                            onMouseMove={(e) =>
                              show(e, `${s.patientId} · ${s.kind === 'inroom-prep' ? 'In-room IV prep' : s.kind[0].toUpperCase() + s.kind.slice(1)}`, [
                                r ? `${r.patientClass} · ${protocolLabel(r)}` : '',
                                `${clock(s.start)}–${clock(s.end)} (${(s.end - s.start).toFixed(1)} min)`,
                                r ? `Room occupancy ${(r.turnoverEnd - r.roomIn).toFixed(1)} min · wait ${r.waitMin.toFixed(0)} min` : '',
                                r?.rerouted ? `Re-routed from ${r.plannedMachine}` : '',
                              ].filter(Boolean))
                            }
                          />
                        );
                      })}
                  {/* reserved-capacity holds */}
                  {MACHINE_IDS.includes(row.id as 'CT-1') &&
                    holds
                      .filter((h) => h.machine === row.id && h.start < cut)
                      .map((h, i) => (
                        <div
                          key={`h${i}`}
                          className="absolute inset-y-1 rounded-[3px] bg-warning/70"
                          style={{ left: x(h.start), width: w(h.start, Math.min(h.end, cut)), backgroundImage: 'repeating-linear-gradient(135deg, rgba(255,255,255,0.45) 0 3px, transparent 3px 6px)' }}
                          onMouseMove={(e) => show(e, 'Reserved-capacity hold', [h.label, `${clock(h.start)}–${clock(h.end)} (${(h.end - h.start).toFixed(1)} min)`])}
                        />
                      ))}
                  {/* prep bays */}
                  {row.id.startsWith('bay-') &&
                    res.prepSegments
                      .filter((p) => `bay-${p.bay}` === row.id && p.start < cut)
                      .map((p, i) => (
                        <div
                          key={i}
                          className="absolute inset-y-1 rounded-[3px] bg-violet-300 hover:opacity-80"
                          style={{ left: x(p.start), width: w(p.start, Math.min(p.end, cut)) }}
                          onMouseMove={(e) => show(e, `${p.patientId} · IV cannulation`, [`Prep Bay ${p.bay}`, `${clock(p.start)}–${clock(p.end)} (${(p.end - p.start).toFixed(1)} min)`, 'Outside the CT room — runs in parallel'])}
                        />
                      ))}
                  {/* arrivals */}
                  {row.id === 'arrivals' &&
                    res.records
                      .filter((r) => (r.patientClass === 'Emergency' || r.patientClass === 'Transfer') && r.arrival < cut)
                      .map((r) => (
                        <div
                          key={r.patientId}
                          className={cn('absolute top-1 bottom-1 w-[3px] -translate-x-1/2 rounded-full', r.patientClass === 'Emergency' ? 'bg-danger' : 'bg-teal')}
                          style={{ left: x(r.arrival) }}
                          onMouseMove={(e) =>
                            show(e, `${r.emergencyId ?? r.transferId} · ${r.patientClass === 'Emergency' ? 'Emergency arrival' : 'Transfer arrival'}`, [
                              `Door ${clock(r.arrival)} → room-in ${clock(r.roomIn)} on ${r.machine}`,
                              r.doorToCT !== null ? `Door-to-CT ${r.doorToCT.toFixed(1)} min` : `Arrival → CT ${(r.roomIn - r.arrival).toFixed(0)} min`,
                            ])
                          }
                        >
                          <span className={cn('absolute -top-0.5 left-1/2 h-2 w-2 -translate-x-1/2 rounded-full ring-2 ring-white', r.patientClass === 'Emergency' ? 'bg-danger' : 'bg-teal')} />
                        </div>
                      ))}
                </div>
              </div>
            ))}
          </div>
        </div>

        {tip && (
          <div className="pointer-events-none absolute z-30 w-max max-w-[280px] rounded-xl border border-black/[0.06] bg-white/95 px-3 py-2 shadow-(--shadow-float) backdrop-blur" style={{ left: Math.min(tip.x + 14, tip.maxX), top: tip.y + 14 }}>
            <div className="text-[12px] font-semibold text-ink">{tip.title}</div>
            {tip.lines.map((l, i) => (
              <div key={i} className="num text-[11.5px] text-muted">
                {l}
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1.5 text-[11.5px] text-muted">
        {[
          ['bg-violet-400', 'In-room IV prep'],
          ['bg-sky-300', 'Room-in & positioning'],
          ['bg-primary', 'Scan'],
          ['bg-danger', 'Emergency scan'],
          ['bg-teal', 'Transfer scan'],
          ['bg-slate-300', 'Turnover'],
          ['bg-violet-300', 'Prep Bay IV'],
          ['bg-warning/70', 'Reserved-capacity hold'],
        ].map(([c, l]) => (
          <span key={l} className="flex items-center gap-1.5">
            <span className={cn('h-2.5 w-2.5 rounded-[3px]', c)} />
            {l}
          </span>
        ))}
        <span className="flex items-center gap-1.5">
          <span className="h-2.5 w-3.5 rounded-[3px] border-[1.5px] border-dashed border-danger/60" />
          Planned emergency buffer
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2.5 w-3.5 rounded-[3px] border-[1.5px] border-dashed border-teal/70" />
          Transfer auto-buffer
        </span>
        <span className="flex items-center gap-1.5">
          <span className="h-2.5 w-3.5 rounded-[3px]" style={{ backgroundImage: HATCH, backgroundColor: '#F1F2F5' }} />
          Idle
        </span>
      </div>
    </Card>
  );
}
