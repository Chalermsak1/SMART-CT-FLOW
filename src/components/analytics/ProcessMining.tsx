import { TriangleAlert, Workflow } from 'lucide-react';
import { useMemo, useState } from 'react';
import { detectBottlenecks } from '../../data/simulation';
import { cn, fixed } from '../../lib/format';
import type { ComparisonResult, PatientClass, ScenarioId } from '../../types';
import { Badge, Card, CardHeader, Segmented } from '../layout/primitives';

const STAGE_COLOR: Record<string, string> = {
  prescan: '#0EA5E9',
  prep: '#8B5CF6',
  positioning: '#60A5FA',
  scan: '#007AFF',
  turnover: '#94A3B8',
  queue: '#F59E0B',
};

type ClassFilter = 'All' | PatientClass;

export function ProcessMining({ comparison }: { comparison: ComparisonResult }) {
  const [scenario, setScenario] = useState<ScenarioId>('smart');
  const [cls, setCls] = useState<ClassFilter>('All');
  const res = scenario === 'smart' ? comparison.smart : comparison.traditional;
  const records = useMemo(() => (cls === 'All' ? res.records : res.records.filter((r) => r.patientClass === cls)), [res, cls]);
  const metrics = useMemo(() => detectBottlenecks(records), [records]);
  const active = metrics.find((m) => m.isActive);
  const counts = useMemo(() => {
    const c: Record<string, number> = { All: res.records.length };
    for (const r of res.records) c[r.patientClass] = (c[r.patientClass] ?? 0) + 1;
    return c;
  }, [res]);

  return (
    <Card className="p-5">
      <CardHeader
        icon={Workflow}
        title="Process Mining"
        thai="วิเคราะห์เวลาแต่ละขั้นตอน"
        subtitle="Five operational stages mined from simulated event timestamps. Amber rows exceed their target."
        right={
          <Segmented
            size="sm"
            label="Scenario"
            value={scenario}
            onChange={setScenario}
            options={[
              { value: 'traditional', label: 'Traditional' },
              { value: 'smart', label: 'Smart' },
            ]}
          />
        }
      />

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Segmented
          size="sm"
          label="Patient class filter"
          value={cls}
          onChange={setCls}
          options={(['All', 'OPD', 'IPD', 'ICU', 'Emergency', 'Transfer'] as ClassFilter[]).map((c) => ({ value: c, label: `${c === 'Transfer' ? 'Inter-Hospital' : c} ${counts[c] ?? 0}` }))}
        />
      </div>

      {records.length === 0 ? (
        <div className="mt-4 rounded-xl bg-canvas py-10 text-center text-[13px] text-muted">No patients of this class in the current cohort.</div>
      ) : (
        <>
          <div className="mt-5">
            <div className="mb-1.5 flex items-center justify-between text-[11.5px] text-muted">
              <span>Share of total patient journey (arrival → room ready)</span>
              <span className="num">{records.length} patients</span>
            </div>
            <div className="flex h-7 overflow-hidden rounded-lg" role="img" aria-label="Stage share of total time">
              {metrics.map((m) => (
                <div
                  key={m.stage}
                  className="h-full transition-[width] duration-300"
                  style={{ width: `${m.share * 100}%`, backgroundColor: STAGE_COLOR[m.stage], opacity: m.stage === 'queue' ? 0.75 : 1 }}
                  title={`${m.label}: ${(m.share * 100).toFixed(0)}%`}
                />
              ))}
            </div>
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted">
              {metrics.map((m) => (
                <span key={m.stage} className="flex items-center gap-1.5">
                  <span className="h-2 w-2 rounded-sm" style={{ backgroundColor: STAGE_COLOR[m.stage] }} />
                  {m.label} <span className="num text-subtle">{(m.share * 100).toFixed(0)}%</span>
                </span>
              ))}
            </div>
          </div>

          <div className="mt-5 overflow-x-auto">
            <table className="w-full min-w-[560px] text-left text-[12.5px]">
              <thead>
                <tr className="border-b border-black/[0.06] text-[11px] uppercase tracking-[0.06em] text-subtle">
                  <th className="py-2 pr-2 font-semibold">Stage</th>
                  <th className="py-2 text-right font-semibold">Average</th>
                  <th className="py-2 text-right font-semibold">Median</th>
                  <th className="py-2 text-right font-semibold">P90</th>
                  <th className="py-2 text-right font-semibold">% total</th>
                  <th className="py-2 text-right font-semibold">Target</th>
                  <th className="py-2 pl-4 font-semibold">Status</th>
                </tr>
              </thead>
              <tbody>
                {metrics.map((m, i) => (
                  <tr key={m.stage} className={cn('border-b border-black/[0.04] transition-colors', m.isBottleneck && 'bg-warning/[0.07]')}>
                    <td className="py-2.5 pr-2">
                      <div className="flex items-center gap-2">
                        <span className="num grid h-5 w-5 place-items-center rounded-md bg-black/[0.05] text-[10.5px] font-semibold text-muted">{m.stage === 'queue' ? '·' : i + 1}</span>
                        <span className={cn('font-medium', m.isBottleneck ? 'text-amber-900' : 'text-ink')}>{m.label}</span>
                      </div>
                    </td>
                    <td className="num py-2.5 text-right font-semibold text-ink">{fixed(m.mean)} m</td>
                    <td className="num py-2.5 text-right text-ink-2">{fixed(m.median)} m</td>
                    <td className={cn('num py-2.5 text-right', m.p90 > m.target ? 'font-semibold text-amber-700' : 'text-ink-2')}>{fixed(m.p90)} m</td>
                    <td className="num py-2.5 text-right text-ink-2">{(m.share * 100).toFixed(0)}%</td>
                    <td className="num py-2.5 text-right text-muted">{m.target} m</td>
                    <td className="py-2.5 pl-4">
                      {m.isActive ? (
                        <Badge tone="warning" icon={TriangleAlert}>
                          Active bottleneck
                        </Badge>
                      ) : m.isBottleneck ? (
                        <Badge tone="warning">{m.stage === 'queue' ? 'Symptom' : 'Over target'}</Badge>
                      ) : (
                        <Badge tone="success">Within target</Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-[12px] text-muted">
            {active ? (
              <>
                Active bottleneck: <span className="font-semibold text-amber-800">{active.label}</span> — P90 {fixed(active.p90)} min vs {active.target} min target. Queue waiting is shown separately as the downstream symptom.
              </>
            ) : (
              'No stage exceeds its target for this filter.'
            )}
          </p>
        </>
      )}
    </Card>
  );
}
