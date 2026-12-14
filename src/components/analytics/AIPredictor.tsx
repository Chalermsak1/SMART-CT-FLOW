import { FlaskConical } from 'lucide-react';
import { memo } from 'react';
import type { ComparisonResult, Insight } from '../../types';
import { ServerPredictions } from '../backend/ServerPredictions';
import { SyntheticTag } from '../layout/primitives';
import { Insights } from './Insights';
import { ProcessMining } from './ProcessMining';
import { ServicePredictor } from './ServicePredictor';

function AIPredictorView({ comparison, insights, seed, patients }: { comparison: ComparisonResult; insights: Insight[]; seed: number; patients: number }) {
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-[26px] font-semibold tracking-[-0.025em] text-ink">AI Predictor</h1>
            <SyntheticTag>Source: Digital Twin cohort #{seed} · {patients} patients</SyntheticTag>
          </div>
          <p className="mt-0.5 text-[13.5px] text-muted">
            <span className="thai">วิเคราะห์คอขวดและทำนายเวลา</span> · Bottleneck analytics and service-time prediction. Change inputs in the Digital Twin tab to re-mine.
          </p>
        </div>
        <div className="flex max-w-[460px] items-start gap-2 rounded-2xl bg-amber-50 px-3.5 py-2.5 text-[12px] leading-snug text-amber-900 ring-1 ring-inset ring-amber-500/20">
          <FlaskConical className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>
            <span className="font-semibold">AI-assisted prototype.</span> Explainable additive formulas on synthetic data — not a clinically validated or trained AI model.
          </span>
        </div>
      </div>

      <div className="grid gap-5 xl:grid-cols-12">
        <div className="xl:col-span-8">
          <ProcessMining comparison={comparison} />
        </div>
        <div className="xl:col-span-4">
          <ServicePredictor />
        </div>
      </div>

      <ServerPredictions />

      <Insights insights={insights} />
    </div>
  );
}

export const AIPredictor = memo(AIPredictorView);
