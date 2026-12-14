import { Ambulance, Check, Circle, Hospital, Navigation, TriangleAlert } from 'lucide-react';
import { useMemo, useState } from 'react';
import {
  CONGESTION_STRETCH,
  MAP_VIEWBOX,
  RECEIVING_HOSPITAL,
  REFERRING_HOSPITALS,
  computeAmbulanceState,
  expectedOccupancy,
  pointOnRoute,
  predictCTReadyTime,
  protocolLabel,
  transferMilestones,
} from '../../data/simulation';
import { clock, cn, countdown, fixed } from '../../lib/format';
import type { AmbulanceState, Patient, PatientRecord, Point, TransferCase, TransferStatus } from '../../types';
import { Badge, Card, CardHeader } from '../layout/primitives';
import type { Tone } from '../layout/primitives';

const STATUS_TONE: Record<TransferStatus, Tone> = {
  'Awaiting Departure': 'neutral',
  'En Route': 'primary',
  'Traffic Delay': 'warning',
  Arriving: 'teal',
  Arrived: 'success',
  'In CT': 'primary',
  Completed: 'success',
};

const path = (pts: Point[]) => pts.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' ');
const sample = (route: Point[], a: number, b: number, n = 24) => Array.from({ length: n + 1 }, (_, i) => pointOnRoute(route, a + ((b - a) * i) / n));

function RouteMap({ transfers, focus, amb }: { transfers: TransferCase[]; focus: TransferCase; amb: AmbulanceState }) {
  const traveled = sample(focus.route, 0, amb.progress);
  const markerColor = amb.inTraffic ? '#D97706' : '#007AFF';
  return (
    <svg viewBox={`0 0 ${MAP_VIEWBOX.width} ${MAP_VIEWBOX.height}`} className="h-full w-full" role="img" aria-label={`Simulated route from ${focus.sourceHospital} to receiving hospital, ${Math.round(amb.progress * 100)}% complete`}>
      <defs>
        <pattern id="grid" width="8" height="8" patternUnits="userSpaceOnUse">
          <path d="M 8 0 L 0 0 0 8" fill="none" stroke="#E2E8F0" strokeWidth="0.15" />
        </pattern>
      </defs>
      <rect x="0" y="0" width={MAP_VIEWBOX.width} height={MAP_VIEWBOX.height} rx="3" fill="#F8FAFC" />
      <rect x="0" y="0" width={MAP_VIEWBOX.width} height={MAP_VIEWBOX.height} rx="3" fill="url(#grid)" />
      {/* other routes */}
      {transfers
        .filter((x) => x.id !== focus.id)
        .map((x) => (
          <path key={x.id} d={path(x.route)} fill="none" stroke="#CBD5E1" strokeWidth="0.45" strokeDasharray="1 1.2" strokeLinecap="round" />
        ))}
      {/* focus route */}
      <path d={path(focus.route)} fill="none" stroke="#CBD5E1" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
      {focus.trafficEvents.map((e, i) => (
        <path key={i} d={path(sample(focus.route, e.atProgress, Math.min(1, e.atProgress + CONGESTION_STRETCH), 8))} fill="none" stroke="#F59E0B" strokeWidth="2.1" strokeLinecap="round" opacity={0.85} />
      ))}
      <path d={path(traveled)} fill="none" stroke="#007AFF" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
      {/* hospitals */}
      {REFERRING_HOSPITALS.map((h) => {
        const isSrc = h.code === focus.sourceCode;
        return (
          <g key={h.code}>
            <circle cx={h.point.x} cy={h.point.y} r={isSrc ? 1.6 : 1} fill={isSrc ? '#0F172A' : '#94A3B8'} />
            <text x={h.point.x} y={h.point.y - 2.4} textAnchor="middle" fontSize={isSrc ? 2.6 : 2.2} fontWeight={isSrc ? 600 : 500} fill={isSrc ? '#0F172A' : '#94A3B8'}>
              {h.code}
            </text>
          </g>
        );
      })}
      <g>
        <rect x={RECEIVING_HOSPITAL.point.x - 2.6} y={RECEIVING_HOSPITAL.point.y - 2.6} width="5.2" height="5.2" rx="1.2" fill="#DC2626" />
        <path d={`M${RECEIVING_HOSPITAL.point.x} ${RECEIVING_HOSPITAL.point.y - 1.6} v3.2 M${RECEIVING_HOSPITAL.point.x - 1.6} ${RECEIVING_HOSPITAL.point.y} h3.2`} stroke="#fff" strokeWidth="0.9" />
        <text x={RECEIVING_HOSPITAL.point.x} y={RECEIVING_HOSPITAL.point.y + 6} textAnchor="middle" fontSize="2.4" fontWeight={600} fill="#0F172A">
          Receiving CT
        </text>
      </g>
      {/* ambulance */}
      {amb.status !== 'Awaiting Departure' && amb.progress < 1 && (
        <g transform={`translate(${amb.position.x} ${amb.position.y})`}>
          <circle r="2.2" fill={markerColor} opacity="0.25">
            <animate attributeName="r" values="2.2;4.6;2.2" dur="1.8s" repeatCount="indefinite" />
            <animate attributeName="opacity" values="0.35;0;0.35" dur="1.8s" repeatCount="indefinite" />
          </circle>
          <circle r="1.9" fill={markerColor} stroke="#fff" strokeWidth="0.7" />
        </g>
      )}
    </svg>
  );
}

export function TransferPanel({ transfers, records, patients, t, etaSync }: { transfers: TransferCase[]; records: PatientRecord[]; patients: Map<string, Patient>; t: number; etaSync: boolean }) {
  const [selected, setSelected] = useState<string>('auto');
  const recById = useMemo(() => new Map(records.map((r) => [r.patientId, r])), [records]);

  const autoPick = (() => {
    const active = transfers.filter((x) => {
      const r = recById.get(x.patientId);
      return x.departureTime <= t && (!r || t < r.turnoverEnd);
    });
    if (active.length) return [...active].sort((a, b) => a.actualArrival - b.actualArrival)[0];
    const upcoming = transfers.filter((x) => x.departureTime > t).sort((a, b) => a.departureTime - b.departureTime);
    if (upcoming.length) return upcoming[0];
    return [...transfers].sort((a, b) => b.departureTime - a.departureTime)[0];
  })();

  const tr = selected === 'auto' ? autoPick : (transfers.find((x) => x.id === selected) ?? autoPick);
  if (!tr) {
    return (
      <Card className="p-5">
        <CardHeader icon={Ambulance} title="Inter-Hospital Transfer ETA" subtitle="No transfers in today's cohort." />
      </Card>
    );
  }
  const rec = recById.get(tr.patientId);
  const patient = patients.get(tr.patientId)!;
  const amb = computeAmbulanceState(tr, t, rec);
  const pred = amb.prediction;
  const ct = predictCTReadyTime(tr, t, etaSync, patient);
  const milestones = transferMilestones(tr, rec, etaSync);
  const machine = rec?.plannedMachine ?? patient.lane;
  const slotDur = expectedOccupancy(patient, false);
  const enRoute = amb.status === 'En Route' || amb.status === 'Traffic Delay' || amb.status === 'Arriving';

  const buffer: { label: string; tone: Tone } = !etaSync
    ? { label: 'Unavailable — ETA Sync off', tone: 'neutral' }
    : t < tr.requestTime
      ? { label: 'Awaiting referral', tone: 'neutral' }
      : !rec || t < rec.arrival
        ? ct.ctReady - t <= 15
          ? { label: `Locked · ${machine} · ${clock(ct.ctReady)}–${clock(ct.ctReady + slotDur)}`, tone: 'warning' }
          : { label: `Reserved · ${machine} · ~${clock(ct.ctReady)}`, tone: 'primary' }
        : t < rec.roomIn
          ? { label: `Active · ${machine} · patient on site`, tone: 'success' }
          : { label: `Used · ${rec.machine} at ${clock(rec.roomIn)}`, tone: 'success' };

  const prepPlan = [
    { label: 'CT protocol pre-selected & injector loaded', at: ct.ctReady - 8 },
    { label: `Stretcher team at ambulance bay`, at: pred.eta - 3 },
    { label: `${machine} queue protected (auto-buffer)`, at: ct.ctReady - 15 },
  ].sort((a, b) => a.at - b.at);

  return (
    <Card className="flex h-full flex-col p-5">
      <CardHeader
        icon={Ambulance}
        tone="danger"
        title="Inter-Hospital Transfer ETA"
        thai="ติดตามรถพยาบาลส่งต่อ"
        subtitle="Simulated ambulance position and traffic — no real GPS, hospital or traffic APIs."
        right={<Badge tone={STATUS_TONE[amb.status]}>{amb.status}</Badge>}
      />

      <div className="mt-3 flex flex-wrap gap-1.5" role="radiogroup" aria-label="Select transfer">
        {[{ id: 'auto', label: 'Auto-follow' }, ...transfers.map((x) => ({ id: x.id, label: x.id }))].map((o) => {
          const active = selected === o.id;
          const r = o.id === 'auto' ? undefined : transfers.find((x) => x.id === o.id);
          const st = r ? computeAmbulanceState(r, t, recById.get(r.patientId)).status : null;
          return (
            <button
              key={o.id}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => setSelected(o.id)}
              className={cn('inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] font-medium ring-1 ring-inset transition-colors duration-150', active ? 'bg-ink text-white ring-ink' : 'bg-white text-ink-2 ring-black/[0.1] hover:bg-black/[0.03]')}
            >
              {st && <span className={cn('h-1.5 w-1.5 rounded-full', st === 'Completed' ? 'bg-success' : st === 'Awaiting Departure' ? 'bg-subtle' : st === 'Traffic Delay' ? 'bg-warning' : 'bg-primary')} aria-hidden />}
              {o.label}
              {o.id === 'auto' && selected === 'auto' && <span className="text-white/70">· {tr.id}</span>}
            </button>
          );
        })}
      </div>

      <div className="mt-4 grid flex-1 gap-4 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-[1.05fr_1fr]">
        <div className="flex flex-col">
          <div className="aspect-[100/64] w-full overflow-hidden rounded-2xl ring-1 ring-black/[0.05]">
            <RouteMap transfers={transfers} focus={tr} amb={amb} />
          </div>
          <div className="mt-2.5 grid grid-cols-3 gap-2 text-center">
            <div className="rounded-xl bg-canvas px-2 py-1.5">
              <div className="num text-[14px] font-semibold text-ink">{fixed(amb.remainingKm)} km</div>
              <div className="text-[10.5px] text-muted">remaining</div>
            </div>
            <div className="rounded-xl bg-canvas px-2 py-1.5">
              <div className={cn('num text-[14px] font-semibold', amb.inTraffic ? 'text-warning' : 'text-ink')}>{Math.round(amb.speedKmh)} km/h</div>
              <div className="text-[10.5px] text-muted">sim. speed</div>
            </div>
            <div className="rounded-xl bg-canvas px-2 py-1.5">
              <div className={cn('num text-[14px] font-semibold', amb.delayAccruedMin > 0.5 ? 'text-warning' : 'text-ink')}>+{fixed(amb.delayAccruedMin)} min</div>
              <div className="text-[10.5px] text-muted">traffic delay</div>
            </div>
          </div>
          {amb.inTraffic && (
            <div className="mt-2 flex items-center gap-2 rounded-xl bg-warning/[0.08] px-3 py-2 text-[12px] font-medium text-amber-800">
              <TriangleAlert className="h-4 w-4 shrink-0" aria-hidden />
              {tr.trafficEvents.find((e) => amb.progress >= e.atProgress && amb.progress <= e.atProgress + CONGESTION_STRETCH)?.label ?? 'Slow traffic'} — ETA recalculated
            </div>
          )}
        </div>

        <div className="flex min-w-0 flex-col gap-3">
          <div>
            <div className="flex items-center gap-1.5 text-[12px] text-muted">
              <Hospital className="h-3.5 w-3.5" aria-hidden />
              {tr.sourceHospital} <span className="text-subtle">· {tr.distanceKm} km · synthetic</span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-1.5">
              <span className="font-mono text-[13px] font-semibold text-ink">{tr.patientId}</span>
              <Badge tone={tr.priority === 'Urgent' ? 'danger' : 'warning'}>{tr.priority}</Badge>
              <Badge tone="neutral">{protocolLabel(patient)}</Badge>
            </div>
            <div className="mt-1 text-[12.5px] text-ink-2">{tr.diagnosis}</div>
          </div>

          <div className="rounded-2xl bg-canvas p-3.5">
            {amb.status === 'Awaiting Departure' ? (
              <>
                <div className="eyebrow">Departs in</div>
                <div className="num text-[28px] font-semibold leading-tight tracking-[-0.02em] text-ink">{countdown(tr.departureTime - t)}</div>
                <div className="num text-[12px] text-muted">
                  Planned ETA {clock(pred.eta)} <span className="text-subtle">± {Math.round(pred.uncertainty)} min</span>
                </div>
              </>
            ) : enRoute ? (
              <>
                <div className="flex items-center justify-between">
                  <span className="eyebrow">Live ETA</span>
                  <Navigation className="h-3.5 w-3.5 text-primary" aria-hidden />
                </div>
                <div className="num text-[28px] font-semibold leading-tight tracking-[-0.02em] text-ink">{countdown(pred.eta - t)}</div>
                <div className="num text-[12.5px] text-ink-2">
                  Arrival <span className="font-semibold">{clock(pred.eta)}</span> <span className="text-muted">± {fixed(pred.uncertainty, 0)} min</span>
                </div>
                <div className="mt-2" aria-label={`Arrival window ${clock(pred.lower)} to ${clock(pred.upper)}`}>
                  <div className="relative h-1.5 rounded-full bg-black/[0.07]">
                    <div
                      className="absolute inset-y-0 rounded-full bg-primary/35"
                      style={{ left: `${Math.max(0, ((pred.lower - t) / (pred.upper - t + 5)) * 100)}%`, right: `${100 - ((pred.upper - t) / (pred.upper - t + 5)) * 100}%` }}
                    />
                    <div className="absolute top-1/2 h-3 w-0.5 -translate-y-1/2 rounded-full bg-primary" style={{ left: `${((pred.eta - t) / (pred.upper - t + 5)) * 100}%` }} />
                  </div>
                  <div className="num mt-1 flex justify-between text-[10.5px] text-subtle">
                    <span>now</span>
                    <span>
                      window {clock(pred.lower)}–{clock(pred.upper)}
                    </span>
                  </div>
                </div>
                <div className="mt-1 text-[10.5px] text-subtle">{pred.basis}</div>
              </>
            ) : (
              <>
                <div className="eyebrow">Arrived</div>
                <div className="num text-[28px] font-semibold leading-tight tracking-[-0.02em] text-ink">{clock(tr.actualArrival)}</div>
                <div className="num text-[12px] text-muted">{rec ? `Arrival → CT room ${fixed(rec.roomIn - rec.arrival)} min` : ''}</div>
              </>
            )}
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div className="rounded-xl bg-canvas px-3 py-2">
              <div className="text-[11px] text-muted">Predicted CT-ready</div>
              <div className="num text-[15px] font-semibold text-ink">{rec && t >= rec.prepEnd ? clock(rec.prepEnd) : clock(ct.ctReady)}</div>
              <div className="num text-[10.5px] text-subtle">{rec && t >= rec.prepEnd ? 'actual' : `+${fixed(ct.handoverMin, 0)} min after arrival`}</div>
            </div>
            <div className="rounded-xl bg-canvas px-3 py-2">
              <div className="text-[11px] text-muted">Auto-Buffer</div>
              <div className="mt-0.5">
                <Badge tone={buffer.tone} className="max-w-full">
                  <span className="truncate">{buffer.label}</span>
                </Badge>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="mt-4 grid gap-4 border-t border-black/[0.06] pt-4 md:grid-cols-2">
        <div>
          <div className="eyebrow mb-1.5">Clinical preparation data</div>
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[12px]">
            <dt className="text-muted">eGFR</dt>
            <dd className="num text-ink-2">{tr.clinical.egfr ? `${tr.clinical.egfr} mL/min/1.73m² ${etaSync ? '(transmitted)' : '(repeat on arrival)'}` : 'Not required'}</dd>
            <dt className="text-muted">IV access</dt>
            <dd className="text-ink-2">{patient.existingLine ? '20G line in situ' : patient.contrast ? (etaSync ? 'Placed pre-departure (checklist)' : 'Insert on arrival') : 'Not required'}</dd>
            <dt className="text-muted">Allergy</dt>
            <dd className="text-ink-2">{tr.clinical.allergy}</dd>
            <dt className="text-muted">Vitals</dt>
            <dd className="num text-ink-2">{tr.clinical.vitals}</dd>
            <dt className="text-muted">Weight</dt>
            <dd className="num text-ink-2">{tr.clinical.weightKg} kg</dd>
          </dl>
        </div>
        <div>
          <div className="eyebrow mb-1.5">Receiving-side timeline</div>
          <ol className="space-y-1">
            {[...milestones.map((m) => ({ label: m.label, at: m.time, kind: 'm' })), ...(etaSync && rec && t < rec.roomIn ? prepPlan.map((p) => ({ label: p.label, at: p.at, kind: 'p' })) : [])]
              .sort((a, b) => a.at - b.at)
              .map((m, i) => {
                const done = t >= m.at;
                return (
                  <li key={i} className="flex items-center gap-2 text-[12px]">
                    {done ? <Check className="h-3.5 w-3.5 shrink-0 text-success" strokeWidth={3} aria-hidden /> : <Circle className="h-3.5 w-3.5 shrink-0 text-subtle" aria-hidden />}
                    <span className={cn('num w-10 shrink-0', done ? 'text-ink-2' : 'text-subtle')}>{clock(m.at)}</span>
                    <span className={cn('truncate', done ? 'text-ink-2' : 'text-muted', m.kind === 'p' && 'italic')}>{m.label}</span>
                  </li>
                );
              })}
          </ol>
        </div>
      </div>
    </Card>
  );
}
