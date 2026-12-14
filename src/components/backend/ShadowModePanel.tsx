import { EyeOff, FlaskConical, Loader, Lock, Play } from 'lucide-react';
import { useEffect, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { ShadowMetricComparison, ShadowResult, ShadowRunRequest } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { cn, fixed } from '../../lib/format';
import { Badge, Button, Card, CardHeader, Segmented, Toggle } from '../layout/primitives';

type Strategy = Extract<ShadowRunRequest, { mode: 'live_snapshot' }>['strategy'];
type Mode = ShadowRunRequest['mode'];

const STRATEGIES: { value: Strategy; label: string; title: string }[] = [
  { value: 'balanced', label: 'Balanced', title: 'Same weights as the live optimizer' },
  { value: 'throughput', label: 'Throughput', title: 'Minimise idle time and finish earlier' },
  { value: 'patient_first', label: 'Patient-first', title: 'Minimise waiting, especially the longest waits' },
  { value: 'batching', label: 'Batching', title: 'Group contrast / protocol to cut changeovers' },
  { value: 'greedy', label: 'Greedy', title: 'Simple earliest-available rule, no optimizer' },
];

const METRICS: { key: string; label: string; unit: string; lowerIsBetter: boolean; pct?: boolean }[] = [
  { key: 'avg_wait_min', label: 'Average wait', unit: 'min', lowerIsBetter: true },
  { key: 'p90_wait_min', label: 'P90 wait', unit: 'min', lowerIsBetter: true },
  { key: 'avg_door_to_ct_min', label: 'Emergency door-to-CT', unit: 'min', lowerIsBetter: true },
  { key: 'transfer_arrival_to_ct_min', label: 'Transfer arrival-to-CT', unit: 'min', lowerIsBetter: true },
  { key: 'idle_min', label: 'Scanner idle time', unit: 'min', lowerIsBetter: true },
  { key: 'overtime_min', label: 'Overtime', unit: 'min', lowerIsBetter: true },
  { key: 'operating_hours', label: 'Operating hours', unit: 'h', lowerIsBetter: true },
  { key: 'throughput_per_hour', label: 'Throughput', unit: '/h', lowerIsBetter: false },
  { key: 'avg_utilization', label: 'Avg utilization', unit: '%', lowerIsBetter: false, pct: true },
  { key: 'schedule_prediction_error_min', label: 'Schedule prediction error', unit: 'min', lowerIsBetter: true },
];

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Shadow run failed');
const isMetric = (v: unknown): v is ShadowMetricComparison => typeof v === 'object' && v !== null && 'operational' in v && 'shadow' in v;

function direction(m: ShadowMetricComparison, lowerIsBetter: boolean): 'better' | 'worse' | 'same' | 'na' {
  if (m.operational === null || m.shadow === null) return 'na';
  const d = m.shadow - m.operational;
  if (Math.abs(d) < 1e-9) return 'same';
  return (d < 0) === lowerIsBetter ? 'better' : 'worse';
}

/**
 * Shadow Mode: the AI plans beside live operations on a read-only copy and reports what it would have done.
 * Results are advisory and are never committed (enforced by the server).
 */
export function ShadowModePanel({ activeVersion }: { activeVersion: number }) {
  const be = useBackend();
  const canRun = be.can('shadow:run');
  const [mode, setMode] = useState<Mode>('live_snapshot');
  const [strategy, setStrategy] = useState<Strategy>('balanced');
  const [prepBay, setPrepBay] = useState(true);
  const [laneSplitting, setLaneSplitting] = useState(true);
  const [etaSync, setEtaSync] = useState(true);
  const [result, setResult] = useState<ShadowResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [recent, setRecent] = useState<ShadowResult[]>([]);

  useEffect(() => {
    let alive = true;
    api.shadowResults(5).then(
      (p) => {
        if (!alive) return;
        setRecent(p.items);
        setResult((r) => r ?? p.items[0] ?? null);
      },
      () => undefined,
    );
    return () => {
      alive = false;
    };
  }, []);

  const run = async () => {
    setBusy(true);
    setErr(null);
    const body: ShadowRunRequest = mode === 'live_snapshot' ? { mode, strategy } : { mode, prep_bay: prepBay, lane_splitting: laneSplitting, eta_sync: etaSync };
    try {
      const r = await api.shadowRun(body);
      setResult(r);
      setRecent((list) => [r, ...list.filter((x) => x.id !== r.id)].slice(0, 5));
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5">
      <CardHeader
        icon={EyeOff}
        tone="neutral"
        title="Shadow Mode"
        thai="โหมดเงา (ไม่กระทบงานจริง)"
        subtitle="The AI plans beside live operations on a read-only copy of today's state. Results are advisory: the server never commits a shadow schedule."
      />
      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,320px)_1fr]">
        <div className="space-y-3">
          <Segmented<Mode>
            label="Shadow mode"
            full
            value={mode}
            onChange={setMode}
            options={[
              { value: 'live_snapshot', label: 'Live snapshot', title: 'Re-plan every patient not yet started, from the current moment' },
              { value: 'day_replay', label: 'Full-day replay', title: "Replay today's synthetic cohort: traditional FIFO vs smart scheduling" },
            ]}
          />
          {mode === 'live_snapshot' ? (
            <div>
              <div className="eyebrow mb-1.5">Strategy</div>
              <Segmented<Strategy> label="Shadow strategy" size="sm" value={strategy} onChange={setStrategy} options={STRATEGIES} className="flex-wrap" />
            </div>
          ) : (
            <div className="space-y-2.5">
              <Toggle checked={prepBay} onChange={setPrepBay} label="Prep bay" />
              <Toggle checked={laneSplitting} onChange={setLaneSplitting} label="Lane splitting" />
              <Toggle checked={etaSync} onChange={setEtaSync} label="ETA sync" />
            </div>
          )}
          <Button variant="primary" icon={busy ? Loader : Play} onClick={() => void run()} disabled={busy || !canRun} title={!canRun ? 'Your role cannot start shadow runs (analyst, radiologic technologist or admin)' : undefined}>
            {busy ? 'Running shadow…' : 'Run shadow'}
          </Button>
          {!canRun && <p className="text-[11.5px] text-muted">Viewing only — your role cannot start shadow runs.</p>}
          {err && <p className="rounded-xl bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">{err}</p>}
          {recent.length > 0 && (
            <div>
              <div className="eyebrow mb-1">Recent runs</div>
              <ul className="space-y-1">
                {recent.map((r) => (
                  <li key={r.id}>
                    <button
                      type="button"
                      onClick={() => setResult(r)}
                      className={cn('flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1 text-left text-[12px] hover:bg-black/[0.04]', result?.id === r.id && 'bg-black/[0.05]')}
                    >
                      <span className="truncate">
                        #{r.id} {r.mode === 'live_snapshot' ? `live · ${r.strategy.replace('_', '-')}` : 'full-day replay'}
                      </span>
                      <span className="num shrink-0 text-muted">{r.sim_at.slice(11, 16)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
        <div className="min-w-0">{result ? <ShadowComparison r={result} activeVersion={activeVersion} /> : <p className="rounded-xl bg-canvas px-3 py-6 text-center text-[12.5px] text-muted">No shadow runs yet. Run one to compare the AI's plan with operations.</p>}</div>
      </div>
    </Card>
  );
}

function ShadowComparison({ r, activeVersion }: { r: ShadowResult; activeVersion: number }) {
  const live = r.mode === 'live_snapshot';
  const disruption = r.comparison.schedule_disruption as { moved_machine: number; shifted_5min: number } | undefined;
  const rows = METRICS.filter((m) => isMetric(r.comparison[m.key]));
  const fmt = (v: number | null, pct?: boolean) => (v === null ? '—' : pct ? `${fixed(v * 100, 0)}%` : fixed(v));
  return (
    <div>
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={r.committed ? 'danger' : 'success'} icon={Lock}>
          {r.committed ? 'Committed (unexpected)' : 'Not committed'}
        </Badge>
        <span className="text-[12px] text-muted">
          {live ? <>Active schedule v{activeVersion} unchanged · {r.alternative_schedule_size} unstarted patients re-planned</> : <>Active schedule v{activeVersion} unchanged · same synthetic cohort, fingerprint {String(r.config.fingerprint ?? '—')}</>}
        </span>
      </div>
      <table className="mt-3 w-full text-[12.5px]">
        <thead>
          <tr className="text-left text-[11px] uppercase tracking-wide text-muted">
            <th className="py-1 font-semibold">Metric</th>
            <th className="py-1 text-right font-semibold">{live ? 'Current schedule' : 'Traditional'}</th>
            <th className="py-1 text-right font-semibold">{live ? `Shadow (${r.strategy.replace('_', '-')})` : 'Smart (AI)'}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((m) => {
            const c = r.comparison[m.key] as ShadowMetricComparison;
            const dir = direction(c, m.lowerIsBetter);
            return (
              <tr key={m.key} data-direction={dir} className="border-t border-black/[0.05]">
                <td className="py-1.5 text-ink-2">{m.label}</td>
                <td className="num py-1.5 text-right text-ink-2">
                  {fmt(c.operational, m.pct)} <span className="text-muted">{m.pct ? '' : m.unit}</span>
                </td>
                <td className={cn('num py-1.5 text-right font-semibold', dir === 'better' ? 'text-emerald-700' : dir === 'worse' ? 'text-red-700' : 'text-ink')}>
                  {fmt(c.shadow, m.pct)} <span className="font-normal text-muted">{m.pct ? '' : m.unit}</span>
                  <span className="sr-only">{dir === 'better' ? ' (better)' : dir === 'worse' ? ' (worse)' : ''}</span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-2 flex flex-wrap gap-x-3 text-[11.5px] text-muted">
        {disruption && (
          <span>
            Disruption if adopted: {disruption.moved_machine} change scanner, {disruption.shifted_5min} shift ≥5 min
          </span>
        )}
        {r.solver?.status && (
          <span>
            <FlaskConical className="mr-0.5 inline h-3 w-3 align-[-1px]" aria-hidden />
            Solver {r.solver.status}
            {r.solver.solve_ms ? ` · ${fixed(r.solver.solve_ms / 1000, 1)} s` : ''}
          </span>
        )}
        <span>{r.events_replayed} simulated events · synthetic data</span>
      </p>
    </div>
  );
}
