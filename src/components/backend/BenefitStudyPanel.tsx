import { CircleAlert, FlaskConical, Loader, RotateCcw, Shuffle } from 'lucide-react';
import { useEffect, useId, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { BenefitBaseline, BenefitCoverage, BenefitMetricSummary, BenefitStudy } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { cn, fixed } from '../../lib/format';
import { Button, Card, CardHeader, Segmented } from '../layout/primitives';

const RERUN_DAYS = 50;
const HEADLINE = ['avg_door_to_ct_min', 'avg_wait_min', 'overtime_min'];

/** Signed minutes with a true minus sign: −10.2 / +15.7. */
const signed = (v: number | undefined, d = 1) => (v === undefined ? '—' : v < 0 ? `−${fixed(-v, d)}` : v > 0 ? `+${fixed(v, d)}` : fixed(0, d));
const share = (v: number | undefined) => (v === undefined ? '—' : `${Math.round(v * 100)}%`);

function verdict(s: BenefitMetricSummary, lowerIsBetter: boolean): 'better' | 'worse' | 'unclear' {
  if (!s.diff_ci95) return 'unclear';
  const [lo, hi] = s.diff_ci95;
  if (lowerIsBetter ? hi < 0 : lo > 0) return 'better';
  if (lowerIsBetter ? lo > 0 : hi < 0) return 'worse';
  return 'unclear';
}

function baselineText(b: BenefitStudy['meta']['baselines'][BenefitBaseline]): string {
  const emergency = b.direct_to_ct
    ? 'sends pre-alerted emergencies straight to CT as fast as the software does (a minute to decide and call, the same transport, a briefed team)'
    : `takes ${b.triage_min} min triage + ${b.transport_min} min transport before an emergency reaches CT`;
  if (b.prep_bay)
    return `Already places IVs in a prep bay, moves waiting patients to an idle room, ${emergency}${b.transfer_preregistered ? ', registers transfers from the referral call' : ''} and re-plans by hand ${b.downtime_react_min} min after a breakdown. What remains is what the software adds.`;
  return `${b.slot_min}-min slots, fixed lanes, IV placed in the scanner room; ${emergency}.`;
}

/** Typical -> strong is what process changes alone give; strong -> smart is what the software adds on top. */
function GainSplit({ sec, metrics }: { sec: BenefitStudy['scenarios'][string]; metrics: [string, BenefitStudy['meta']['metrics'][string]][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] text-[12.5px]">
        <caption className="mb-2 text-left text-[12.5px] font-semibold text-ink">
          Where the gain over a typical department comes from: {sec.label}
        </caption>
        <thead>
          <tr className="text-left text-[11px] text-muted">
            <th scope="col" className="py-1.5 font-medium">Metric (mean per day)</th>
            <th scope="col" className="py-1.5 text-right font-medium">Typical department</th>
            <th scope="col" className="py-1.5 text-right font-medium">Process changes, no software</th>
            <th scope="col" className="py-1.5 text-right font-medium">The software on top (95% CI)</th>
            <th scope="col" className="py-1.5 text-right font-medium">Smart</th>
          </tr>
        </thead>
        <tbody className="num">
          {metrics.map(([k, spec]) => {
            const t = sec.summary.typical[k];
            const s = sec.summary.strong[k];
            if (!t?.n || !s?.n) return null;
            const v = verdict(s, spec.lower_is_better);
            return (
              <tr key={k} className="border-t border-black/[0.05]">
                <th scope="row" className="py-1.5 text-left font-sans font-normal text-ink-2">{spec.label}</th>
                <td className="py-1.5 text-right text-ink-2">{fixed(t.baseline_mean)} {spec.unit}</td>
                <td className="py-1.5 text-right text-ink-2">{signed((s.baseline_mean ?? 0) - (t.baseline_mean ?? 0))}</td>
                <td className={cn('py-1.5 text-right font-semibold', v === 'better' ? 'text-success' : v === 'worse' ? 'text-warning' : 'text-muted')}>
                  {signed(s.diff_mean)} <span className="font-normal text-subtle">({signed(s.diff_ci95?.[0])} to {signed(s.diff_ci95?.[1])})</span>
                  {v === 'worse' && <span className="ml-1">worse</span>}
                </td>
                <td className="py-1.5 text-right font-semibold text-ink">{fixed(s.smart_mean)} {spec.unit}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="mt-1.5 text-[11.5px] leading-snug text-subtle">
        Process changes: prep bay, an idle room taking waiting patients, pre-alerted emergencies sent straight to CT, transfers registered before they arrive. The software&apos;s own part is
        the day planned from predicted room times, rooms chosen and held for emergencies, transfers planned from their ETA, and a re-plan proposed minutes after a breakdown.
      </p>
    </div>
  );
}

/** Headline tile: the mean difference, its 95% interval, and how often a single day went smart's way. */
function HeadlineTile({ label, unit, s, lowerIsBetter, days }: { label: string; unit: string; s: BenefitMetricSummary; lowerIsBetter: boolean; days: number }) {
  const v = verdict(s, lowerIsBetter);
  return (
    <div role="group" aria-label={label} className="rounded-2xl bg-fill/70 px-4 py-3">
      <div className="text-[11.5px] font-medium text-muted">{label}</div>
      {s.n ? (
        <>
          <div className="num mt-0.5 flex items-baseline gap-1.5">
            <span className="text-[24px] font-semibold tracking-[-0.02em] text-ink">{signed(s.diff_mean)}</span>
            <span className="text-[12px] font-medium text-muted">{unit}</span>
            {v === 'worse' && (
              <span className="ml-1 inline-flex items-center gap-1 text-[12px] font-semibold text-warning">
                <CircleAlert className="h-3.5 w-3.5" aria-hidden /> worse
              </span>
            )}
            {v === 'unclear' && <span className="ml-1 text-[12px] font-semibold text-muted">no clear difference</span>}
          </div>
          <div className="num mt-0.5 text-[11.5px] text-subtle">
            95% CI {signed(s.diff_ci95?.[0])} to {signed(s.diff_ci95?.[1])} · better on {share(s.better_share)} of {s.n === days ? days : s.n} days
          </div>
        </>
      ) : (
        <div className="mt-1 text-[12px] text-muted">No such events in these days</div>
      )}
    </div>
  );
}

/** Each simulated day's difference as a dot, the mean's 95% interval as a bar, against zero. */
function DayStrip({ values, s, label, unit }: { values: (number | null)[]; s: BenefitMetricSummary; label: string; unit: string }) {
  const [hover, setHover] = useState(false);
  const tipId = useId();
  const xs = values.filter((v): v is number => v !== null);
  if (!xs.length || !s.diff_ci95) return null;
  const W = 168;
  const H = 30;
  const lo = Math.min(0, s.diff_ci95[0], ...xs);
  const hi = Math.max(0, s.diff_ci95[1], ...xs);
  const pad = (hi - lo) * 0.05 || 1;
  const x = (v: number) => ((v - (lo - pad)) / (hi - lo + 2 * pad)) * W;
  const tip = `${label}: single days from ${signed(s.daily_p10)} to ${signed(s.daily_p90)} ${unit} (10th to 90th percentile), median ${signed(s.daily_p50)}; mean ${signed(s.diff_mean)} (95% CI ${signed(s.diff_ci95[0])} to ${signed(s.diff_ci95[1])}). Left of the dashed line: smart better.`;
  return (
    <div className="relative" onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)} onFocus={() => setHover(true)} onBlur={() => setHover(false)}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={tip} tabIndex={0} aria-describedby={hover ? tipId : undefined} className="block rounded focus-visible:outline-2">
        <line x1={x(0)} x2={x(0)} y1={1} y2={H - 1} className="stroke-black/30" strokeWidth={1} strokeDasharray="2 2" />
        {xs.map((v, i) => (
          <circle key={i} cx={x(v)} cy={4 + ((i * 7919) % 15)} r={1.7} className="fill-primary/40" />
        ))}
        <rect x={x(s.diff_ci95[0])} y={H - 8} width={Math.max(3, x(s.diff_ci95[1]) - x(s.diff_ci95[0]))} height={5} rx={2.5} className="fill-ink" />
      </svg>
      {hover && (
        <div id={tipId} role="tooltip" className="pointer-events-none absolute bottom-full right-0 z-10 mb-1 w-[260px] rounded-xl border border-black/[0.06] bg-white/95 px-3 py-2 text-[11.5px] leading-snug text-ink-2 shadow-(--shadow-float) backdrop-blur">
          {tip}
        </div>
      )}
    </div>
  );
}

function CoverageList({ c }: { c: BenefitCoverage }) {
  const rows: { name: string; value: number | null; target: number; n: number }[] = [
    { name: 'Duration P80', value: c.duration_p80, target: 0.8, n: c.duration_n },
    { name: 'Duration P90', value: c.duration_p90, target: 0.9, n: c.duration_n },
    { name: 'Transfer CT-ready P80', value: c.eta_p80, target: 0.8, n: c.eta_n },
    { name: 'Transfer CT-ready P90', value: c.eta_p90, target: 0.9, n: c.eta_n },
  ];
  return (
    <ul aria-label="How often predictions held" className="space-y-2">
      {rows.map((r) => {
        const below = r.value !== null && r.value < r.target - 0.02;
        return (
          <li key={r.name} className="grid grid-cols-[150px_1fr_auto] items-center gap-3 text-[12px] max-sm:grid-cols-[1fr_auto]">
            <span className="text-ink-2">{r.name}</span>
            <span className="relative h-2 rounded-full bg-black/[0.06] max-sm:col-span-2 max-sm:row-start-2" aria-hidden>
              <span className="absolute inset-y-0 left-0 rounded-full bg-primary/70" style={{ width: `${(r.value ?? 0) * 100}%` }} />
              <span className="absolute -inset-y-1 w-[2px] rounded bg-ink" style={{ left: `calc(${r.target * 100}% - 1px)` }} />
            </span>
            <span className="num whitespace-nowrap text-right text-ink-2">
              <span className="font-semibold text-ink">{r.value === null ? '—' : share(r.value)}</span> · target {share(r.target)}
              {below && (
                <span className="ml-1.5 inline-flex items-center gap-1 font-semibold text-warning">
                  <CircleAlert className="h-3 w-3" aria-hidden /> below target
                </span>
              )}
              <span className="sr-only"> ({r.n} predictions)</span>
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** The benefit study: smart vs traditional over many seeded synthetic days, with its uncertainty (GET /analytics/benefit). */
export function BenefitStudyPanel() {
  const be = useBackend();
  const enabled = be.mode === 'backend' && !!be.user;
  const [stored, setStored] = useState<BenefitStudy | null>(null);
  const [live, setLive] = useState<BenefitStudy | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [scenario, setScenario] = useState('normal');
  const [baseline, setBaseline] = useState<BenefitBaseline>('strong');

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    api.benefit().then(
      (d) => !cancelled && setStored(d),
      (e) => !cancelled && setErr(e instanceof ApiError ? e.message : 'Could not load the benefit study'),
    );
    return () => {
      cancelled = true;
    };
  }, [enabled]);

  if (!enabled) return null;
  const study = live ?? stored;

  const rerun = async () => {
    setRunning(true);
    setErr(null);
    try {
      setLive(await api.rerunBenefit(RERUN_DAYS, 10_000 + Math.floor(Math.random() * 1_000_000)));
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'The re-run failed');
    } finally {
      setRunning(false);
    }
  };

  const sec = study?.scenarios[scenario] ?? (study ? Object.values(study.scenarios)[0] : undefined);
  const metrics = study ? Object.entries(study.meta.metrics) : [];
  const sens = study ? Object.values(study.sensitivity) : [];

  return (
    <Card className="p-5">
      <CardHeader
        icon={FlaskConical}
        tone="neutral"
        title={study ? `Measured benefit across ${study.meta.days} simulated days per scenario` : 'Measured benefit across many simulated days'}
        thai="ผลประโยชน์ที่วัดได้พร้อมช่วงความไม่แน่นอน"
        subtitle="Smart CT Flow and a traditional department run the same synthetic patients, day after day. The 95% interval shows how precisely the simulation pins the average; the dots show single days."
        right={!study && !err && <Loader className="h-4 w-4 animate-spin text-muted" aria-label="Loading" />}
      />
      {err && (
        <p role="alert" className="mt-3 rounded-xl bg-red-50 px-3 py-2 text-[12.5px] text-red-800">
          {err}
        </p>
      )}
      {study && sec && (
        <div className="mt-4 space-y-5">
          <div className="flex flex-wrap items-center gap-3">
            <Segmented label="Scenario" size="sm" value={scenario} onChange={setScenario} options={Object.entries(study.scenarios).map(([k, v]) => ({ value: k, label: v.label, title: v.description }))} />
            <Segmented
              label="Compared with"
              size="sm"
              value={baseline}
              onChange={setBaseline}
              options={[
                { value: 'strong' as const, label: 'Strong traditional (no software)' },
                { value: 'typical' as const, label: 'Typical traditional' },
              ]}
            />
            {live && (
              <span className="num rounded-full bg-primary/10 px-2.5 py-1 text-[11.5px] font-semibold text-primary">
                Fresh run · seeds {live.meta.seeds[0]}–{live.meta.seeds[1]} · {live.meta.days} days
              </span>
            )}
          </div>
          <p className="-mt-2 text-[12px] leading-relaxed text-muted">
            <span className="font-semibold text-ink-2">{sec.label}:</span> {sec.description}. <span className="font-semibold text-ink-2">{study.meta.baselines[baseline].label}:</span> {baselineText(study.meta.baselines[baseline])}
          </p>

          <div className="grid gap-3 sm:grid-cols-3">
            {HEADLINE.filter((k) => study.meta.metrics[k]).map((k) => (
              <HeadlineTile key={k} label={study.meta.metrics[k].label} unit={study.meta.metrics[k].unit} s={sec.summary[baseline][k]} lowerIsBetter={study.meta.metrics[k].lower_is_better} days={study.meta.days} />
            ))}
          </div>

          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-[12.5px]">
              <caption className="sr-only">
                {sec.label}: smart minus traditional per metric, mean over {study.meta.days} days with its 95% interval
              </caption>
              <thead>
                <tr className="text-left text-[11px] text-muted">
                  <th scope="col" className="py-1.5 font-medium">Metric (mean per day)</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Traditional</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Smart</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Difference (95% CI)</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Smart better</th>
                  <th scope="col" className="py-1.5 pl-4 font-medium">Single days · ← smart better</th>
                </tr>
              </thead>
              <tbody className="num">
                {metrics.map(([k, spec]) => {
                  const s = sec.summary[baseline][k];
                  if (!s?.n) return null;
                  const v = verdict(s, spec.lower_is_better);
                  return (
                    <tr key={k} className="border-t border-black/[0.05] align-middle">
                      <th scope="row" className="py-1.5 text-left font-sans font-normal text-ink-2">{spec.label}</th>
                      <td className="py-1.5 text-right text-ink-2">{fixed(s.baseline_mean)} {spec.unit}</td>
                      <td className="py-1.5 text-right font-semibold text-ink">{fixed(s.smart_mean)} {spec.unit}</td>
                      <td className={cn('py-1.5 text-right font-semibold', v === 'better' ? 'text-success' : v === 'worse' ? 'text-warning' : 'text-muted')}>
                        {signed(s.diff_mean)} <span className="font-normal text-subtle">({signed(s.diff_ci95?.[0])} to {signed(s.diff_ci95?.[1])})</span>
                        {v === 'worse' && <span className="ml-1">worse</span>}
                      </td>
                      <td className="py-1.5 text-right text-ink-2">{share(s.better_share)}</td>
                      <td className="py-1.5 pl-4">
                        <DayStrip values={sec.daily_diff[baseline][k] ?? []} s={s} label={spec.label} unit={spec.unit} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <p className="mt-1.5 flex flex-wrap items-center justify-end gap-x-4 gap-y-1 text-[11px] text-subtle" aria-hidden>
              <span className="inline-flex items-center gap-1.5">
                <svg width="8" height="8">
                  <circle cx="4" cy="4" r="2.5" className="fill-primary/50" />
                </svg>
                one simulated day
              </span>
              <span className="inline-flex items-center gap-1.5">
                <svg width="16" height="6">
                  <rect width="16" height="5" y="0.5" rx="2.5" className="fill-ink" />
                </svg>
                95% interval of the mean
              </span>
              <span className="inline-flex items-center gap-1.5">
                <svg width="2" height="12">
                  <line x1="1" x2="1" y1="0" y2="12" className="stroke-black/40" strokeWidth={1} strokeDasharray="2 2" />
                </svg>
                no difference
              </span>
            </p>
          </div>

          <GainSplit sec={sec} metrics={metrics} />

          <div className="grid gap-5 lg:grid-cols-2">
            <div>
              <h3 className="mb-2 text-[12.5px] font-semibold text-ink">How often the prediction ranges held: {sec.label}</h3>
              <CoverageList c={sec.coverage} />
              <p className="mt-2 text-[11.5px] leading-snug text-subtle">A P80 range should hold for 80% of patients. Below target means the ranges are too narrow and need calibration on local data.</p>
            </div>
            {sens.length > 0 && (
              <div>
                <h3 className="mb-2 text-[12.5px] font-semibold text-ink">If real durations differ from the predictions (normal day, vs strong traditional)</h3>
                <table className="w-full text-[12px]">
                  <thead>
                    <tr className="text-left text-[11px] text-muted">
                      <th scope="col" className="py-1 font-medium">True room times</th>
                      {HEADLINE.map((k) => (
                        <th key={k} scope="col" className="py-1 text-right font-medium">{study.meta.metrics[k]?.label}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="num">
                    {sens.map((x) => (
                      <tr key={x.label} className="border-t border-black/[0.05]">
                        <th scope="row" className="py-1 text-left font-sans font-normal text-ink-2">{x.label}</th>
                        {HEADLINE.map((k) => {
                          const s = x.summary.strong[k];
                          const v = s ? verdict(s, study.meta.metrics[k]?.lower_is_better ?? true) : 'unclear';
                          return (
                            <td key={k} className={cn('py-1 text-right', v === 'worse' ? 'font-semibold text-warning' : 'text-ink-2')}>
                              {signed(s?.diff_mean)} min{v === 'worse' ? ' worse' : ''}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="rounded-2xl bg-fill/70 px-4 py-3 text-[11.5px] leading-relaxed text-muted">
            <p className="font-semibold text-ink-2">What this does and does not show</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              <li>Synthetic patients in a simulated department: model output, not measurements from a hospital.</li>
              <li>Both traditional departments are models too. The strong one is credited with every process change a department can make without software, so most of the gain over a typical department is not the software&apos;s (see the split above).</li>
              <li>The 95% intervals cover the variation between simulated days only, not how well the model matches a real department.</li>
              <li>The day-plan rule (spare hours become slack between patients, never tighter than P50 × 1.15) and the duration calibration the simulation predicts with were fitted on seeds 1001–1030; the stored study uses seeds 1–200. A real department must calibrate on its own room times.</li>
            </ul>
          </div>

          <div className="flex flex-wrap items-center gap-3 text-[11px] text-subtle">
            <span className="num font-mono">
              {study.meta.source === 'stored' ? 'stored study' : 'fresh run'} · seeds {study.meta.seeds[0]}–{study.meta.seeds[1]} · {study.meta.simulated_days.toLocaleString()} simulated days · {study.meta.unserved_total} patients unserved ·
              profile {study.meta.synthetic_profile}
              {study.meta.source === 'stored' && ' · reproduce: python scripts/benefit_study.py'}
            </span>
            <span className="ml-auto flex gap-2">
              {live && (
                <Button size="sm" variant="ghost" icon={RotateCcw} onClick={() => setLive(null)}>
                  Show the stored {stored?.meta.days ?? 200}-day study
                </Button>
              )}
              {be.can('analytics:run') && (
                <Button size="sm" icon={running ? Loader : Shuffle} onClick={() => void rerun()} disabled={running} title="Simulates every scenario again on new random days (about 5 seconds)">
                  {running ? `Simulating ${RERUN_DAYS * 6} days…` : `Re-run on ${RERUN_DAYS} new days`}
                </Button>
              )}
            </span>
          </div>
        </div>
      )}
    </Card>
  );
}
