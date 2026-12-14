import { BrainCircuit } from 'lucide-react';
import type { AccuracyReport } from '../../api/types';
import { fixed, pct } from '../../lib/format';
import { Badge, Card, CardHeader } from '../layout/primitives';
import type { Tone } from '../layout/primitives';

/** Below this many completed scans a coverage percentage is mostly noise, so it is shown but not judged. */
const MIN_JUDGED = 30;
/** Coverage within ±5 points of the nominal level counts as on target (≈ ±1 s.e. at n≈64). */
const TOLERANCE = 0.05;

function verdict(cov: number, target: number, n: number): { label: string; tone: Tone } {
  if (n < MIN_JUDGED) return { label: 'few scans yet', tone: 'neutral' };
  if (cov < target - TOLERANCE) return { label: 'too narrow', tone: 'warning' };
  if (cov > target + TOLERANCE) return { label: 'conservative', tone: 'neutral' };
  return { label: 'on target', tone: 'success' };
}

function Tile({ label, value, children }: { label: string; value: string; children?: React.ReactNode }) {
  return (
    <div data-tile className="rounded-xl bg-canvas px-3 py-2">
      <div className="text-[11px] text-muted">{label}</div>
      <div className="num text-[17px] font-semibold text-ink">{value}</div>
      {children}
    </div>
  );
}

function CoverageTile({ label, cov, target, n }: { label: string; cov: number | undefined; target: number; n: number }) {
  const v = cov === undefined ? null : verdict(cov, target, n);
  return (
    <Tile label={label} value={cov === undefined ? '—' : pct(cov)}>
      <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
        <span className="num text-[11px] text-muted">target {pct(target)}</span>
        {v && <Badge tone={v.tone}>{v.label}</Badge>}
      </div>
    </Tile>
  );
}

const factorText = (f: NonNullable<AccuracyReport['calibration']>['factors']) =>
  (['p50', 'p80', 'p90'] as const)
    .filter((k) => f[k] !== undefined)
    .map((k) => `${k.toUpperCase()} ×${fixed(f[k], 2)}`)
    .join(' · ');

export function AccuracyCard({ acc }: { acc: AccuracyReport | null }) {
  const targets = acc?.targets ?? { p80: 0.8, p90: 0.9 };
  return (
    <Card className="p-5">
      <CardHeader icon={BrainCircuit} tone="neutral" title="Prediction accuracy" subtitle="Predicted vs actual room time, completed patients today" />
      {acc && acc.n === 0 && <p className="mt-4 rounded-xl bg-canvas px-3 py-3 text-[12.5px] text-muted">No completed scans yet — coverage appears once patients finish.</p>}
      {acc && acc.n > 0 && (
        <div className="mt-4 grid grid-cols-2 gap-2">
          <Tile label="Completed" value={String(acc.n)} />
          <Tile label="MAE (P50)" value={acc.mae_p50_min !== undefined ? `${fixed(acc.mae_p50_min, 2)} min` : '—'} />
          <CoverageTile label="P80 coverage" cov={acc.coverage_p80} target={targets.p80} n={acc.n} />
          <CoverageTile label="P90 coverage" cov={acc.coverage_p90} target={targets.p90} n={acc.n} />
          <p className="col-span-2 text-[11px] leading-snug text-muted">
            Coverage = share of completed scans that finished within the predicted P80 / P90 room time.
            {acc.calibration && (
              <>
                {' '}
                Calibration ({acc.calibration.model}): {acc.calibration.method}
                {Object.keys(acc.calibration.factors).length > 0 && <span className="num"> · {factorText(acc.calibration.factors)}</span>}.
              </>
            )}
          </p>
          {acc.synthetic_holdout && (
            <p className="num col-span-2 text-[11px] text-muted">
              Synthetic hold-out (n={acc.synthetic_holdout.active.n}): MAE {fixed(acc.synthetic_holdout.active.mae_p50, 2)} min · P80 {pct(acc.synthetic_holdout.active.coverage_p80)} · P90 {pct(acc.synthetic_holdout.active.coverage_p90)}
            </p>
          )}
        </div>
      )}
    </Card>
  );
}
