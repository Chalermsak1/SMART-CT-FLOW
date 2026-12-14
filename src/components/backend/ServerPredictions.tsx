import { Activity, BrainCircuit, Loader, Server, Siren } from 'lucide-react';
import { useEffect, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { ApiCategory, ApiMachineId, ApiMobility, ApiProtocol, DurationPrediction, ForecastResponse, ProcessMiningResponse } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { cn, fixed, pct } from '../../lib/format';
import { Badge, Card, CardHeader, Segmented, Toggle } from '../layout/primitives';

type Accuracy = Awaited<ReturnType<typeof api.accuracy>>;

const PHASE_TONE: Record<string, string> = { pre_scan: 'bg-teal', scan: 'bg-primary', turnover: 'bg-slate-400' };

function DurationCard() {
  const [protocol, setProtocol] = useState<ApiProtocol>('abdomen');
  const [contrast, setContrast] = useState(true);
  const [mobility, setMobility] = useState<ApiMobility>('ambulatory');
  const [category, setCategory] = useState<ApiCategory>('OPD');
  const [machine, setMachine] = useState<ApiMachineId>('CT-2');
  const [res, setRes] = useState<{ key: string; data: DurationPrediction } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const key = [protocol, contrast, mobility, category, machine].join('|');
  useEffect(() => {
    let cancelled = false;
    const id = window.setTimeout(() => {
      api.predictDuration({ protocol, contrast, mobility, category, machine_id: machine }).then(
        (data) => !cancelled && (setRes({ key, data }), setErr(null)),
        (e) => !cancelled && setErr(e instanceof ApiError ? e.message : 'Prediction failed'),
      );
    }, 200);
    return () => {
      cancelled = true;
      window.clearTimeout(id);
    };
  }, [key, protocol, contrast, mobility, category, machine]);
  const p = res?.data;
  const total = p ? p.components.reduce((a, c) => a + c.median, 0) : 1;
  return (
    <Card className="flex h-full flex-col p-5">
      <CardHeader icon={BrainCircuit} tone="primary" title="Room-time prediction (server)" subtitle={<>POST /api/v1/ai/predict/duration · {p ? <span className="font-mono">{p.active_model ?? p.model}</span> : 'loading…'}</>} right={res?.key !== key && <Loader className="h-4 w-4 animate-spin text-muted" aria-label="Predicting" />} />
      <div className="mt-4 space-y-2.5">
        <Segmented size="sm" full label="Protocol" value={protocol} onChange={setProtocol} options={[{ value: 'brain', label: 'Brain' }, { value: 'chest', label: 'Chest' }, { value: 'abdomen', label: 'Abd/Pel' }, { value: 'cta', label: 'CTA' }]} />
        <Segmented size="sm" full label="Mobility" value={mobility} onChange={setMobility} options={[{ value: 'ambulatory', label: 'Walk-in' }, { value: 'wheelchair', label: 'Wheelchair' }, { value: 'stretcher', label: 'Stretcher' }, { value: 'icu', label: 'ICU bed' }]} />
        <Segmented size="sm" full label="Patient category" value={category} onChange={setCategory} options={(['OPD', 'IPD', 'ICU', 'ER', 'TRANSFER'] as const).map((c) => ({ value: c, label: c === 'TRANSFER' ? 'Transfer' : c }))} />
        <div className="flex items-center justify-between gap-3">
          <Segmented size="sm" label="Scanner" value={machine} onChange={setMachine} options={[{ value: 'CT-1', label: 'CT-1' }, { value: 'CT-2', label: 'CT-2' }]} />
          <div className="min-w-0 flex-1">
            <Toggle checked={contrast} onChange={setContrast} label="IV contrast" />
          </div>
        </div>
      </div>
      {err && <p className="mt-3 rounded-xl bg-red-50 px-3 py-2 text-[12.5px] text-red-800">{err}</p>}
      {p && (
        <>
          <div className="mt-4 grid grid-cols-3 gap-2">
            {(['p50', 'p80', 'p90'] as const).map((q) => (
              <div key={q} className={cn('rounded-xl px-3 py-2', q === 'p50' ? 'bg-primary/[0.07]' : 'bg-canvas')}>
                <div className="text-[11px] uppercase text-muted">{q}</div>
                <div className="num text-[20px] font-semibold text-ink">
                  {fixed(p[q])} <span className="text-[11.5px] font-medium text-muted">min</span>
                </div>
              </div>
            ))}
          </div>
          <div className="mt-3 flex h-2.5 overflow-hidden rounded-full bg-black/[0.05]" aria-hidden>
            {p.components.map((c) => (
              <span key={c.name} className={cn('h-full border-r border-white/70', PHASE_TONE[c.phase])} style={{ width: `${(c.median / total) * 100}%` }} />
            ))}
          </div>
          <ul className="mt-2 space-y-0.5 text-[11.5px]">
            {p.components.map((c) => (
              <li key={c.name} className="num flex items-center justify-between gap-2">
                <span className="flex min-w-0 items-center gap-1.5 truncate text-ink-2">
                  <span className={cn('h-2 w-2 shrink-0 rounded-full', PHASE_TONE[c.phase])} aria-hidden />
                  {c.name}
                </span>
                <span className="shrink-0 text-muted">
                  {fixed(c.median)} · P90 {fixed(c.p90)} min
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}

export function ServerPredictions() {
  const be = useBackend();
  const enabled = be.mode === 'backend';
  const [forecast, setForecast] = useState<ForecastResponse | null>(null);
  const [mining, setMining] = useState<ProcessMiningResponse | null>(null);
  const [acc, setAcc] = useState<Accuracy | null>(null);
  const minute = Math.floor((be.snapshot?.clock.minute ?? 0) / 15);
  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    void Promise.allSettled([api.forecast(12), api.processMining(), api.accuracy()]).then(([f, m, a]) => {
      if (cancelled) return;
      if (f.status === 'fulfilled') setForecast(f.value);
      if (m.status === 'fulfilled') setMining(m.value);
      if (a.status === 'fulfilled') setAcc(a.value);
    });
    return () => {
      cancelled = true;
    };
  }, [enabled, minute]);
  if (!enabled) return null;
  const maxExp = Math.max(0.5, ...(forecast?.hours.map((h) => h.expected) ?? [0]));
  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2">
        <Server className="h-4 w-4 text-primary" aria-hidden />
        <h2 className="text-[17px] font-semibold tracking-[-0.015em] text-ink">Live operations models</h2>
        <Badge tone="primary">server</Badge>
        <span className="text-[12px] text-muted">Trained / calibrated on today's synthetic operational data — refreshed every 15 simulated minutes</span>
      </div>
      <div className="grid gap-5 xl:grid-cols-12">
        <div className="xl:col-span-4">
          <DurationCard />
        </div>
        <div className="space-y-5 xl:col-span-8">
          <Card className="p-5">
            <CardHeader icon={Activity} tone="teal" title="Process mining — today's completed patients" subtitle={mining ? `${mining.patients} patients · bottleneck: ${mining.stages.find((s) => s.bottleneck)?.label ?? 'none'}` : 'Loading…'} />
            {mining && (
              <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {mining.stages.map((s) => (
                  <div key={s.id} className={cn('rounded-xl px-3 py-2 ring-1 ring-inset', s.bottleneck ? 'bg-amber-50 ring-amber-500/30' : 'bg-canvas ring-black/[0.04]')}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[12px] font-semibold text-ink">{s.label}</span>
                      {s.bottleneck && <Badge tone="warning">bottleneck</Badge>}
                    </div>
                    <div className="num mt-1 text-[11.5px] text-ink-2">
                      mean {fixed(s.mean)} · P90 {fixed(s.p90)} <span className="text-muted">/ target {fixed(s.target, 0)} min</span>
                    </div>
                    <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-black/[0.06]">
                      <span className={cn('block h-full rounded-full', s.score > 1 ? 'bg-warning' : 'bg-success')} style={{ width: `${Math.min(100, (s.score / 2) * 100)}%` }} />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>
          <div className="grid gap-5 md:grid-cols-2">
            <Card className="p-5">
              <CardHeader icon={Siren} tone="danger" title="Emergency demand forecast" subtitle={forecast ? `${fixed(forecast.expected_total)} expected in the next 12 h · ${forecast.model}` : 'Loading…'} />
              {forecast && (
                <>
                  <div className="mt-4 flex h-24 items-end gap-1" role="img" aria-label="Expected emergencies per hour">
                    {forecast.hours.map((h) => (
                      <div key={h.hour} className="flex flex-1 flex-col items-center gap-1" title={`${String(h.hour % 24).padStart(2, '0')}:00 — expected ${fixed(h.expected, 2)}, P90 ${h.p90_count}, buffer ${fixed(h.buffer_min, 0)} min`}>
                        <span className="w-full rounded-t bg-danger/70" style={{ height: `${Math.max(3, (h.expected / maxExp) * 80)}px` }} />
                        <span className="num text-[9.5px] text-subtle">{String(h.hour % 24).padStart(2, '0')}</span>
                      </div>
                    ))}
                  </div>
                  <p className="num mt-2 text-[11px] text-muted">
                    Backtest MAE {fixed(forecast.backtest.mae_model, 2)} vs naive last-week {fixed(forecast.backtest.mae_naive_last_week, 2)} per hour ({forecast.backtest.holdout_hours} h holdout). Buffers are suggestions — staff decide.
                  </p>
                </>
              )}
            </Card>
            <Card className="p-5">
              <CardHeader icon={BrainCircuit} tone="neutral" title="Prediction accuracy" subtitle="Predicted vs actual room time, completed patients today" />
              {acc && (
                <div className="mt-4 grid grid-cols-2 gap-2">
                  {[
                    ['Completed', String(acc.n)],
                    ['MAE (P50)', acc.mae_p50_min !== undefined ? `${fixed(acc.mae_p50_min, 2)} min` : '—'],
                    ['P80 coverage', acc.coverage_p80 !== undefined ? pct(acc.coverage_p80) : '—'],
                    ['P90 coverage', acc.coverage_p90 !== undefined ? pct(acc.coverage_p90) : '—'],
                  ].map(([k, v]) => (
                    <div key={k} className="rounded-xl bg-canvas px-3 py-2">
                      <div className="text-[11px] text-muted">{k}</div>
                      <div className="num text-[17px] font-semibold text-ink">{v}</div>
                    </div>
                  ))}
                  {acc.synthetic_holdout && (
                    <p className="num col-span-2 text-[11px] text-muted">
                      Synthetic hold-out (n={acc.synthetic_holdout.active.n}): MAE {fixed(acc.synthetic_holdout.active.mae_p50, 2)} min · P80 {pct(acc.synthetic_holdout.active.coverage_p80)} · P90 {pct(acc.synthetic_holdout.active.coverage_p90)}
                    </p>
                  )}
                </div>
              )}
            </Card>
          </div>
        </div>
      </div>
    </div>
  );
}
