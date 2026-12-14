import { Ambulance, Gauge, HeartPulse, Lightbulb, Siren, Syringe } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { Insight } from '../../types';
import { Badge, Card, CardHeader } from '../layout/primitives';

const ICON: Record<Insight['category'], LucideIcon> = {
  'IV Preparation': Syringe,
  'ICU Positioning': HeartPulse,
  'CT Workload': Gauge,
  'Transfer ETA': Ambulance,
  Emergency: Siren,
};

export function Insights({ insights }: { insights: Insight[] }) {
  return (
    <Card className="p-5">
      <CardHeader icon={Lightbulb} tone="warning" title="Bottleneck Insights" thai="ข้อเสนอแนะเชิงปฏิบัติการ" subtitle="Generated from the current Digital Twin results — every number below is calculated from the simulation." />
      <div className="mt-4 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {insights.map((i) => {
          const Icon = ICON[i.category];
          return (
            <article key={i.id} className="flex flex-col rounded-2xl border border-black/[0.06] bg-white p-4 transition-shadow duration-200 hover:shadow-(--shadow-card)">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="grid h-8 w-8 place-items-center rounded-xl bg-black/[0.04] text-ink-2">
                    <Icon className="h-4 w-4" aria-hidden />
                  </span>
                  <span className="text-[11.5px] font-medium text-muted">{i.category}</span>
                </div>
                <Badge tone={i.severity === 'high' ? 'danger' : i.severity === 'medium' ? 'warning' : 'neutral'}>{i.severity === 'high' ? 'High impact' : i.severity === 'medium' ? 'Medium' : 'Low'}</Badge>
              </div>
              <h3 className="mt-3 text-[14px] font-semibold text-ink">{i.title}</h3>
              <p className="mt-1 text-[12.5px] leading-snug text-ink-2">{i.issue}</p>
              <div className="mt-3 rounded-xl bg-canvas px-3 py-2">
                <div className="num text-[19px] font-semibold tracking-[-0.01em] text-ink">{i.metric}</div>
                <div className="text-[11px] text-muted">{i.metricLabel}</div>
              </div>
              <p className="mt-3 text-[12px] leading-snug text-muted">
                <span className="font-semibold text-ink-2">Impact · </span>
                {i.impact}
              </p>
              <p className="mt-2 flex-1 text-[12px] leading-snug text-muted">
                <span className="font-semibold text-primary-strong">Suggested intervention · </span>
                {i.intervention}
              </p>
            </article>
          );
        })}
      </div>
    </Card>
  );
}
