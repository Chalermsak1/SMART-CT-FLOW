import { Activity, Clock, Gauge, Hourglass, Siren, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { cn, fixed } from '../../lib/format';
import type { ComparisonResult, KpiDelta } from '../../types';
import { Card } from '../layout/primitives';

const META: Record<string, { icon: LucideIcon; fmt: (v: number | null, total?: number) => string; ref: string }> = {
  avgWait: { icon: Hourglass, fmt: (v) => `${fixed(v)} min`, ref: '42 → 13 min' },
  operatingHours: { icon: Clock, fmt: (v) => `${fixed(v)} h`, ref: '14.8 → 9.4 h' },
  doorToCT: { icon: Siren, fmt: (v) => (v === null ? 'No cases' : `${fixed(v)} min`), ref: '24 → 3 min' },
  throughput: { icon: Activity, fmt: (v) => `${fixed(v, 0)} /day`, ref: '72 → 105+ /day' },
  utilization: { icon: Gauge, fmt: (v) => `${fixed(v, 0)}%`, ref: 'balanced lanes' },
  withinHours: { icon: Users, fmt: (v, total) => `${fixed(v, 0)}${total ? ` / ${total}` : ''}`, ref: 'by 19:00' },
};

function KpiCompare({ d, totalA, totalB }: { d: KpiDelta; totalA: number; totalB: number }) {
  const m = META[d.key];
  const Icon = m.icon;
  const good = d.improvementPct !== null && d.improvementPct > 0.5;
  const bad = d.improvementPct !== null && d.improvementPct < -0.5;
  const withTotal = d.key === 'withinHours';
  return (
    <Card className="p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Icon className="h-4 w-4 text-muted" aria-hidden />
          <span className="text-[12.5px] font-medium text-muted">{d.label}</span>
        </div>
        {d.improvementPct !== null && (
          <span className={cn('num rounded-full px-2 py-0.5 text-[11.5px] font-semibold', good ? 'bg-success/10 text-success' : bad ? 'bg-danger/10 text-danger' : 'bg-black/[0.05] text-muted')}>
            {good ? '▲' : bad ? '▼' : '='} {Math.abs(d.improvementPct).toFixed(0)}%
          </span>
        )}
      </div>
      <div className="mt-3 grid grid-cols-2 gap-3">
        <div>
          <div className="text-[11px] font-medium text-trad">A · Traditional</div>
          <div className="num mt-0.5 text-[19px] font-semibold tracking-[-0.01em] text-ink-2">{m.fmt(d.traditional, withTotal ? totalA : undefined)}</div>
        </div>
        <div>
          <div className="text-[11px] font-medium text-primary">B · Smart</div>
          <div className="num mt-0.5 text-[19px] font-semibold tracking-[-0.01em] text-ink">{m.fmt(d.smart, withTotal ? totalB : undefined)}</div>
        </div>
      </div>
      <div className="mt-2 text-[10.5px] text-subtle">Reference target: {m.ref} · values above are calculated</div>
    </Card>
  );
}

export function ComparisonKpis({ comparison }: { comparison: ComparisonResult }) {
  return (
    <div className="grid grid-cols-2 gap-4 xl:grid-cols-3">
      {comparison.deltas.map((d) => (
        <KpiCompare key={d.key} d={d} totalA={comparison.traditional.kpis.totalPatients} totalB={comparison.smart.kpis.totalPatients} />
      ))}
    </div>
  );
}
