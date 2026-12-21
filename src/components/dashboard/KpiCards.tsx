import { CircleCheck, Gauge, Hourglass, TrendingDown, TrendingUp, TriangleAlert } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { LiveKpis } from '../../data/simulation';
import { cn, fixed, pct } from '../../lib/format';
import { Card, Progress } from '../layout/primitives';

export function KpiShell({ icon: Icon, label, tone, children, footer }: { icon: LucideIcon; label: string; tone: string; children: React.ReactNode; footer?: React.ReactNode }) {
  return (
    <Card className="flex flex-col p-5">
      <div className="flex items-center gap-2">
        <span className={cn('grid h-7 w-7 place-items-center rounded-lg', tone)}>
          <Icon className="h-4 w-4" aria-hidden />
        </span>
        <span className="text-[12.5px] font-medium text-muted">{label}</span>
      </div>
      <div className="mt-3 flex-1">{children}</div>
      {footer && <div className="mt-3 text-[12px] text-muted">{footer}</div>}
    </Card>
  );
}

export function KpiCards({ k, remainingEta }: { k: LiveKpis; remainingEta: string }) {
  const delta = k.avgWait - k.baselineWait;
  const sevTone = k.bottleneckSeverity === 'alert' ? 'text-warning bg-warning/10' : k.bottleneckSeverity === 'watch' ? 'text-amber-700 bg-amber-100/70' : 'text-success bg-success/10';
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      <KpiShell icon={CircleCheck} label="Daily Progress" tone="bg-primary/10 text-primary" footer={<>{k.total - k.completed} remaining · {k.emergenciesHandled} emergencies handled · est. finish {remainingEta}</>}>
        <div className="num flex items-baseline gap-1">
          <span className="text-[34px] font-semibold leading-none tracking-[-0.02em] text-ink">{k.completed}</span>
          <span className="text-[17px] font-medium text-subtle">/ {k.total}</span>
          <span className="ml-auto text-[13px] font-semibold text-primary">{pct(k.completed / Math.max(1, k.total))}</span>
        </div>
        <Progress value={k.completed / Math.max(1, k.total)} className="mt-3 h-2" label="Daily progress" />
      </KpiShell>

      <KpiShell icon={Hourglass} label="Average Wait Time" tone="bg-teal/10 text-teal" footer={<>Traditional baseline {fixed(k.baselineWait)} min · same cohort, same hour</>}>
        <div className="num flex items-baseline gap-1">
          <span className="text-[34px] font-semibold leading-none tracking-[-0.02em] text-ink">{fixed(k.avgWait)}</span>
          <span className="text-[15px] font-medium text-subtle">min</span>
          <span className={cn('ml-auto inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] font-semibold', delta <= 0 ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning')}>
            {delta <= 0 ? <TrendingDown className="h-3.5 w-3.5" aria-hidden /> : <TrendingUp className="h-3.5 w-3.5" aria-hidden />}
            {delta <= 0 ? '−' : '+'}
            {fixed(Math.abs(delta))} min
          </span>
        </div>
        <div className="mt-3 flex items-center gap-2 text-[11.5px] text-subtle">
          <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-black/[0.06]">
            <span className="block h-full rounded-full bg-teal transition-[width] duration-300" style={{ width: `${Math.min(100, (k.avgWait / Math.max(1, k.baselineWait, k.avgWait)) * 100)}%` }} />
          </span>
          <span>vs baseline</span>
        </div>
      </KpiShell>

      <KpiShell icon={Gauge} label="Machine Utilization" tone="bg-primary/10 text-primary" footer="Room occupied ÷ time since 08:00 (room-in → turnover end)">
        <div className="space-y-2.5">
          {(['CT-1', 'CT-2'] as const).map((m) => (
            <div key={m}>
              <div className="num flex items-baseline justify-between text-[13px]">
                <span className="font-medium text-ink-2">{m}</span>
                <span className="text-[20px] font-semibold leading-none tracking-[-0.01em] text-ink">{pct(k.utilization[m])}</span>
              </div>
              <Progress value={k.utilization[m]} tone={m === 'CT-1' ? 'primary' : 'teal'} className="mt-1.5 h-1.5" label={`${m} utilization`} />
            </div>
          ))}
        </div>
      </KpiShell>

      <KpiShell icon={TriangleAlert} label="Bottleneck Status" tone={sevTone}>
        <div className={cn('text-[20px] font-semibold leading-tight tracking-[-0.01em]', k.bottleneckSeverity === 'ok' ? 'text-success' : 'text-amber-700')}>{k.bottleneckLabel}</div>
        <div className="mt-1.5 text-[12.5px] leading-snug text-muted">{k.bottleneckDetail}</div>
        <div className="mt-2.5 flex gap-1" aria-hidden>
          {['ok', 'watch', 'alert'].map((s, i) => (
            <span key={s} className={cn('h-1.5 flex-1 rounded-full', ['ok', 'watch', 'alert'].indexOf(k.bottleneckSeverity) >= i ? (i === 0 ? 'bg-success' : 'bg-warning') : 'bg-black/[0.07]')} />
          ))}
        </div>
      </KpiShell>
    </div>
  );
}
