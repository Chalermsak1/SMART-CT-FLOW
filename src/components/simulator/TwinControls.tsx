import { Ambulance, Dices, Fingerprint, Pause, Play, RotateCcw, SlidersHorizontal, Split, StepForward, Syringe } from 'lucide-react';
import { TWIN_SPEEDS } from '../../hooks/useSimulation';
import type { DigitalTwinState } from '../../hooks/useSimulation';
import { Badge, Button, Card, CardHeader, Segmented, Slider, Toggle } from '../layout/primitives';

export function TwinControls({ twin }: { twin: DigitalTwinState }) {
  const { config, cohort, comparison } = twin;
  const nScheduled = cohort.patients.filter((p) => p.patientClass !== 'Emergency').length;
  const running = twin.status === 'running';
  return (
    <Card className="p-5">
      <CardHeader icon={SlidersHorizontal} title="Simulation Controls" thai="ตั้งค่าการจำลอง" subtitle="Every change re-runs both scenarios instantly." />

      <div className="mt-5 space-y-5">
        <Slider label="Daily Patients" value={config.dailyPatients} min={60} max={120} onChange={(v) => twin.update({ dailyPatients: v })} unit="/day" hint="default 95" />
        <Slider label="Emergency Cases / Day" value={config.emergencyPerDay} min={0} max={15} onChange={(v) => twin.update({ emergencyPerDay: v })} unit="cases" hint="stroke / trauma" />
      </div>

      <div className="mt-6 space-y-4 border-t border-black/[0.06] pt-5">
        <div className="eyebrow">Scenario B — Smart CT Flow levers</div>
        <Toggle icon={Syringe} checked={config.prepBay} onChange={(v) => twin.update({ prepBay: v })} label="Pre-Scan Prep Bay" description="3 bays place IV lines outside the room in parallel. Off → IV is inserted inside the CT room." />
        <Toggle icon={Split} checked={config.laneSplitting} onChange={(v) => twin.update({ laneSplitting: v })} label="Dynamic Lane Splitting" description="Idle scanner absorbs eligible overflow from the other lane. Off → static CT-1 / CT-2 lanes." />
        <Toggle icon={Ambulance} checked={config.etaSync} onChange={(v) => twin.update({ etaSync: v })} label="Inter-Hospital ETA Sync" description="Predicted CT-ready time reserves an auto-buffer; data shared pre-arrival. Off → manual registration on arrival." />
        <p className="rounded-xl bg-canvas px-3 py-2 text-[11.5px] leading-snug text-muted">Scenario A always runs fixed 15-min slots, static lanes, in-room IV and manual transfer coordination.</p>
      </div>

      <div className="mt-6 space-y-3 border-t border-black/[0.06] pt-5">
        <div className="flex items-center justify-between">
          <span className="eyebrow">Playback</span>
          <Badge tone={running ? 'primary' : twin.status === 'complete' ? 'success' : 'neutral'}>{twin.status === 'complete' ? 'Complete' : twin.status === 'running' ? 'Running' : twin.status === 'paused' ? 'Paused' : 'Ready'}</Badge>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <Button variant="primary" icon={running ? Pause : Play} onClick={running ? twin.pause : twin.run}>
            {running ? 'Pause' : twin.status === 'paused' ? 'Resume' : 'Run'}
          </Button>
          <Button icon={StepForward} onClick={twin.step} title="Advance 15 simulated minutes">
            Step +15m
          </Button>
          <Button icon={RotateCcw} onClick={twin.reset} title="Restore default inputs (95 patients, all levers on, 4 emergencies, seed 9520)">
            Reset
          </Button>
          <Button icon={Dices} onClick={twin.newCohort} title="Generate a new deterministic synthetic cohort">
            New Cohort
          </Button>
        </div>
        <Segmented full size="sm" label="Playback speed" value={twin.rate} onChange={twin.setRate} options={TWIN_SPEEDS.map((s) => ({ value: s.rate, label: s.label }))} />
      </div>

      <div className="mt-5 rounded-2xl bg-gradient-to-br from-violet-50 to-sky-50 p-3.5 ring-1 ring-inset ring-violet-500/10">
        <div className="flex items-center gap-2 text-[12.5px] font-semibold text-ink">
          <Fingerprint className="h-4 w-4 text-violet-600" aria-hidden />
          Synthetic cohort #{config.seed}
        </div>
        <div className="num mt-1 text-[11.5px] leading-relaxed text-muted">
          {nScheduled} scheduled (incl. {cohort.transfers.length} transfers) + {cohort.emergencies.length} emergencies
          <br />
          Fingerprint <span className="font-mono text-ink-2">{cohort.fingerprint}</span>
        </div>
        <div className="mt-2">
          {comparison.identicalInputs ? <Badge tone="success">Identical inputs for A &amp; B ✓</Badge> : <Badge tone="danger">Input mismatch</Badge>}
        </div>
      </div>
    </Card>
  );
}
