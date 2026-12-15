import { Check, Layers, Minus } from 'lucide-react';
import { memo } from 'react';
import type { DigitalTwinState } from '../../hooks/useSimulation';
import { TWIN_START } from '../../hooks/useSimulation';
import { clock, cn } from '../../lib/format';
import type { SimulationResult } from '../../types';
import { Card, Progress, SyntheticTag } from '../layout/primitives';
import { ComparisonKpis } from './ComparisonKpis';
import { Timeline } from './Timeline';
import { TwinCharts } from './TwinCharts';
import { TwinControls } from './TwinControls';
import { ServerShadowMode } from '../backend/ServerShadowMode';
import { BenefitStudyPanel } from '../backend/BenefitStudyPanel';
import { ServerTwinValidation } from '../backend/ServerTwinValidation';

function ScenarioCard({ res, tone, title, thai, features, playhead }: { res: SimulationResult; tone: 'a' | 'b'; title: string; thai: string; features: { label: string; on: boolean }[]; playhead: number }) {
  const done = res.records.filter((r) => r.scanEnd <= playhead).length;
  const total = res.records.length;
  const inRoom = res.records.filter((r) => r.roomIn <= playhead && playhead < r.turnoverEnd).length;
  const waiting = res.records.filter((r) => r.arrival <= playhead && playhead < r.roomIn).length;
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className={cn('text-[11px] font-semibold uppercase tracking-[0.08em]', tone === 'a' ? 'text-trad' : 'text-primary')}>{tone === 'a' ? 'Scenario A' : 'Scenario B'}</div>
          <div className="text-[16px] font-semibold tracking-[-0.01em] text-ink">{title}</div>
          <div className="thai text-[12px] text-muted">{thai}</div>
        </div>
        <div className="num text-right">
          <div className="text-[22px] font-semibold leading-none tracking-[-0.02em] text-ink">
            {done}
            <span className="text-[13px] font-medium text-subtle">/{total}</span>
          </div>
          <div className="mt-1 text-[11px] text-muted">
            scanned · {inRoom} in room · {waiting} waiting
          </div>
        </div>
      </div>
      <Progress value={done / Math.max(1, total)} tone={tone === 'a' ? 'warning' : 'primary'} className="mt-3 h-1.5" label={`${title} progress`} />
      <ul className="mt-3 flex flex-wrap gap-x-3 gap-y-1">
        {features.map((f) => (
          <li key={f.label} className={cn('flex items-center gap-1 text-[11.5px]', f.on ? 'text-ink-2' : 'text-subtle line-through')}>
            {f.on ? <Check className={cn('h-3 w-3', tone === 'a' ? 'text-trad' : 'text-success')} strokeWidth={3} aria-hidden /> : <Minus className="h-3 w-3" aria-hidden />}
            {f.label}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function DigitalTwinView({ twin, active }: { twin: DigitalTwinState; active: boolean }) {
  const { comparison, config } = twin;
  const complete = twin.status === 'complete';
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-[26px] font-semibold tracking-[-0.025em] text-ink">Digital Twin</h1>
            <SyntheticTag>Discrete-event simulation</SyntheticTag>
          </div>
          <p className="mt-0.5 text-[13.5px] text-muted">
            <span className="thai">จำลอง Before vs. After</span> · Same synthetic cohort and emergency events run through both operating models.
          </p>
        </div>
        <div className="flex items-center gap-2 rounded-full bg-white px-3 py-1.5 shadow-(--shadow-card) ring-1 ring-black/[0.05]">
          <Layers className="h-4 w-4 text-primary" aria-hidden />
          <span className="num text-[13px] font-semibold text-ink">{complete ? 'Full day' : clock(Math.max(TWIN_START, twin.playhead))}</span>
          <span className="text-[12px] text-muted">{complete ? 'results' : twin.status}</span>
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-12">
        <aside className="lg:col-span-4 xl:col-span-3">
          <div className="lg:sticky lg:top-[88px]">
            <TwinControls twin={twin} />
          </div>
        </aside>
        <div className="space-y-5 lg:col-span-8 xl:col-span-9">
          <div className="grid gap-4 md:grid-cols-2">
            <ScenarioCard
              res={comparison.traditional}
              tone="a"
              title="Traditional Queue"
              thai="คิวแบบดั้งเดิม"
              playhead={twin.playhead}
              features={[
                { label: 'Fixed 15-min slots', on: true },
                { label: 'IV inside room', on: true },
                { label: 'Static lanes', on: true },
                { label: 'Manual transfers', on: true },
                { label: 'Emergency interruptions', on: true },
              ]}
            />
            <ScenarioCard
              res={comparison.smart}
              tone="b"
              title="Smart CT Flow"
              thai="คิวอัจฉริยะ"
              playhead={twin.playhead}
              features={[
                { label: 'Variable service-time slots', on: true },
                { label: 'Parallel Prep Bay', on: config.prepBay },
                { label: 'Dynamic lane splitting', on: config.laneSplitting },
                { label: 'Predictive arrival / ETA sync', on: config.etaSync },
                { label: 'Emergency buffers', on: config.emergencyPerDay > 0 },
                { label: 'Human-approved re-routing', on: true },
              ]}
            />
          </div>
          <ComparisonKpis comparison={comparison} />
          {/* charts measure their container, so only mount them while visible */}
          {active && <TwinCharts comparison={comparison} flow={twin.flow} />}
          {active && <ServerTwinValidation config={config} />}
          {active && <BenefitStudyPanel />}
          {active && <ServerShadowMode />}
        </div>
      </div>

      <Timeline comparison={comparison} playhead={twin.playhead} complete={complete} />
    </div>
  );
}

export const DigitalTwin = memo(DigitalTwinView);
