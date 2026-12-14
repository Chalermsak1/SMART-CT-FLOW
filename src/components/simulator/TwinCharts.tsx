import { Activity, BarChart3, Clock, Gauge, Hourglass, Siren } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import { Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { SERVICE_WINDOW_HOURS, calculateEmergencyDoorToCT, percentile } from '../../data/simulation';
import type { ComparisonResult } from '../../types';
import { Card } from '../layout/primitives';

export const COLOR_A = '#94A3B8';
export const COLOR_B = '#007AFF';
const AXIS = { fontSize: 11, fill: '#707075' }; // axis labels are text: 4.5:1 (matches --color-subtle)
const GRID = '#EEF0F3';
const TOOLTIP = {
  contentStyle: { borderRadius: 12, border: '1px solid rgba(0,0,0,0.06)', boxShadow: '0 10px 30px -12px rgba(15,23,42,0.25)', fontSize: 12, padding: '8px 10px' },
  labelStyle: { fontWeight: 600, color: '#1d1d1f', marginBottom: 2 },
  cursor: { fill: 'rgba(0,0,0,0.035)' },
};
const LEGEND = { wrapperStyle: { fontSize: 11.5, paddingTop: 4 }, iconType: 'circle' as const, iconSize: 8 };

function ChartCard({ icon: Icon, title, caption, children }: { icon: LucideIcon; title: string; caption: ReactNode; children: ReactNode }) {
  return (
    <Card className="flex flex-col p-4">
      <div className="flex items-center gap-2">
        <Icon className="h-4 w-4 text-muted" aria-hidden />
        <h3 className="text-[13.5px] font-semibold text-ink">{title}</h3>
      </div>
      <p className="mt-0.5 text-[11.5px] leading-snug text-muted">{caption}</p>
      <div className="mt-3 h-[200px]">{children}</div>
    </Card>
  );
}

const num1 = (v: unknown) => (typeof v === 'number' ? v.toFixed(1) : String(v));

export function TwinCharts({ comparison, flow }: { comparison: ComparisonResult; flow: { hour: string; tradArrivals: number; smartArrivals: number; tradDone: number; smartDone: number }[] }) {
  const A = comparison.traditional;
  const B = comparison.smart;
  const waitData = [
    { metric: 'Average', A: A.kpis.avgWait, B: B.kpis.avgWait },
    { metric: 'Median', A: A.kpis.medianWait, B: B.kpis.medianWait },
    { metric: 'P90', A: A.kpis.p90Wait, B: B.kpis.p90Wait },
  ];
  const opsData = [
    { name: 'Traditional', hours: A.kpis.operatingHours, fill: COLOR_A },
    { name: 'Smart', hours: B.kpis.operatingHours, fill: COLOR_B },
  ];
  const utilData = (['CT-1', 'CT-2'] as const).map((m) => ({ machine: m, A: A.kpis.utilization[m] * 100, B: B.kpis.utilization[m] * 100 }));
  const thrData = [
    { metric: 'Capacity /day', A: A.kpis.throughputCapacity, B: B.kpis.throughputCapacity },
    { metric: 'Done by 19:00', A: A.kpis.completedWithinHours, B: B.kpis.completedWithinHours },
  ];
  const dA = calculateEmergencyDoorToCT(A.records);
  const dB = calculateEmergencyDoorToCT(B.records);
  const emData = dA.values.map((v) => ({ id: v.id, A: v.value, B: dB.values.find((x) => x.id === v.id)?.value ?? 0 }));
  const roomA = A.records.map((r) => r.turnoverEnd - r.roomIn);
  const roomB = B.records.map((r) => r.turnoverEnd - r.roomIn);

  return (
    <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
      <ChartCard icon={Hourglass} title="Waiting time — before vs after" caption="Minutes in department not spent in active check-in, lab or preparation.">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={waitData} barGap={3} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke={GRID} />
            <XAxis dataKey="metric" tick={AXIS} axisLine={false} tickLine={false} />
            <YAxis tick={AXIS} axisLine={false} tickLine={false} unit="m" />
            <Tooltip {...TOOLTIP} formatter={(v) => `${num1(v)} min`} />
            <Legend {...LEGEND} />
            <Bar dataKey="A" name="Traditional" fill={COLOR_A} radius={[6, 6, 0, 0]} />
            <Bar dataKey="B" name="Smart" fill={COLOR_B} radius={[6, 6, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>

      <ChartCard icon={Clock} title="Total daily operating time" caption={`08:00 → last room ready. Dashed line = ${SERVICE_WINDOW_HOURS}-hour standard service window.`}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={opsData} layout="vertical" margin={{ top: 22, right: 16, left: 8, bottom: 0 }}>
            <CartesianGrid horizontal={false} stroke={GRID} />
            <XAxis type="number" tick={AXIS} axisLine={false} tickLine={false} unit="h" domain={[0, (dataMax: number) => Math.ceil(Math.max(dataMax, SERVICE_WINDOW_HOURS) + 1)]} />
            <YAxis type="category" dataKey="name" tick={AXIS} axisLine={false} tickLine={false} width={74} />
            <Tooltip {...TOOLTIP} formatter={(v) => `${num1(v)} hours`} />
            <ReferenceLine x={SERVICE_WINDOW_HOURS} stroke="#D97706" strokeDasharray="4 3" label={{ value: `${SERVICE_WINDOW_HOURS} h window`, position: 'top', fontSize: 10.5, fill: '#B45309' }} />
            <Bar dataKey="hours" name="Operating hours" radius={[0, 8, 8, 0]} barSize={28}>
              {opsData.map((d) => (
                <Cell key={d.name} fill={d.fill} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>

      <ChartCard icon={Gauge} title="CT-1 and CT-2 utilization" caption="Room occupied ÷ operating span. Static lanes overload CT-2 while CT-1 idles.">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={utilData} barGap={3} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke={GRID} />
            <XAxis dataKey="machine" tick={AXIS} axisLine={false} tickLine={false} />
            <YAxis tick={AXIS} axisLine={false} tickLine={false} unit="%" domain={[0, 100]} />
            <Tooltip {...TOOLTIP} formatter={(v) => `${num1(v)}%`} />
            <Legend {...LEGEND} />
            <Bar dataKey="A" name="Traditional" fill={COLOR_A} radius={[6, 6, 0, 0]} />
            <Bar dataKey="B" name="Smart" fill={COLOR_B} radius={[6, 6, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>

      <ChartCard icon={BarChart3} title="Throughput" caption={`Capacity = patients ÷ operating hours × ${SERVICE_WINDOW_HOURS} h. Room time P50: ${percentile(roomA, 0.5).toFixed(1)} → ${percentile(roomB, 0.5).toFixed(1)} min.`}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={thrData} barGap={3} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke={GRID} />
            <XAxis dataKey="metric" tick={AXIS} axisLine={false} tickLine={false} />
            <YAxis tick={AXIS} axisLine={false} tickLine={false} />
            <Tooltip {...TOOLTIP} formatter={(v) => `${Math.round(Number(v))} patients`} />
            <Legend {...LEGEND} />
            <Bar dataKey="A" name="Traditional" fill={COLOR_A} radius={[6, 6, 0, 0]} />
            <Bar dataKey="B" name="Smart" fill={COLOR_B} radius={[6, 6, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </ChartCard>

      <ChartCard icon={Siren} title="Emergency response — door-to-CT" caption="Per emergency event, same arrival times in both scenarios. Door → scan start.">
        {emData.length === 0 ? (
          <div className="grid h-full place-items-center rounded-xl bg-canvas text-[12.5px] text-muted">No emergencies — raise Emergency Cases / Day.</div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={emData} barGap={2} margin={{ top: 4, right: 4, left: -18, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke={GRID} />
              <XAxis dataKey="id" tick={AXIS} axisLine={false} tickLine={false} interval={0} />
              <YAxis tick={AXIS} axisLine={false} tickLine={false} unit="m" />
              <Tooltip {...TOOLTIP} formatter={(v) => `${num1(v)} min`} />
              <Legend {...LEGEND} />
              <Bar dataKey="A" name="Traditional" fill={COLOR_A} radius={[5, 5, 0, 0]} />
              <Bar dataKey="B" name="Smart" fill="#DC2626" radius={[5, 5, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        )}
      </ChartCard>

      <ChartCard icon={Activity} title="Hourly patient arrivals & completions" caption="Bars = arrivals per hour (personalised arrival times in B). Lines = scans completed.">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={flow} margin={{ top: 4, right: 4, left: -22, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke={GRID} />
            <XAxis dataKey="hour" tick={AXIS} axisLine={false} tickLine={false} interval={1} />
            <YAxis tick={AXIS} axisLine={false} tickLine={false} allowDecimals={false} />
            <Tooltip {...TOOLTIP} />
            <Legend {...LEGEND} />
            <Bar dataKey="tradArrivals" name="Arrivals A" fill={COLOR_A} radius={[4, 4, 0, 0]} />
            <Bar dataKey="smartArrivals" name="Arrivals B" fill="#7DB8FF" radius={[4, 4, 0, 0]} />
            <Line dataKey="tradDone" name="Done A" stroke="#475569" strokeWidth={2} dot={false} type="monotone" />
            <Line dataKey="smartDone" name="Done B" stroke={COLOR_B} strokeWidth={2} dot={false} type="monotone" />
          </ComposedChart>
        </ResponsiveContainer>
      </ChartCard>
    </div>
  );
}
