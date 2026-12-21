import { Pause, Play, Plus, RotateCcw, StepForward } from 'lucide-react';
import { memo, useMemo, useState } from 'react';
import { MACHINE_IDS, getLiveKpis, getMachineLiveState, getPrepBayLiveState } from '../../data/simulation';
import { LIVE_SPEEDS } from '../../hooks/useSimulation';
import type { LiveOrchestratorState } from '../../hooks/useSimulation';
import { useToast } from '../../hooks/useToast';
import { clock, clockSec } from '../../lib/format';
import { Button, Segmented, SyntheticTag } from '../layout/primitives';
import { EmergencyModal } from './EmergencyModal';
import { EventLog } from './EventLog';
import { KpiCards } from './KpiCards';
import { MachineCard } from './MachineCard';
import { PrepBayPanel } from './PrepBayPanel';
import { TransferPanel } from './TransferPanel';

function LiveOrchestratorView({ live }: { live: LiveOrchestratorState }) {
  const { result, baseline, patients, clock: c, scenario } = live;
  const t = c.time;
  const toast = useToast();
  const [modalOpen, setModalOpen] = useState(false);

  const machines = MACHINE_IDS.map((m) => getMachineLiveState(result, m, t));
  const prep = getPrepBayLiveState(result, patients, t);
  const kpis = getLiveKpis(result, baseline, t, prep);
  const roomMinutesSaved = useMemo(() => result.prepSegments.filter((s) => s.end <= t).reduce((a, s) => a + (s.end - s.start), 0), [result, t]);
  const ended = t >= live.endTime - 1e-6;

  return (
    <div className="space-y-5">
      {/* toolbar */}
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-[26px] font-semibold tracking-[-0.025em] text-ink">Live Orchestrator</h1>
            <SyntheticTag>Simulated day · cohort #{scenario.cohort.seed}</SyntheticTag>
          </div>
          <p className="mt-0.5 text-[13.5px] text-muted">
            <span className="thai">หน้าจอควบคุมหน้างาน</span> · Chief Radiographer dashboard — {scenario.config.dailyPatients} scheduled patients, 2 CT machines, smart flow
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-2 rounded-[13px] bg-white px-2 py-1.5 shadow-(--shadow-card) ring-1 ring-black/[0.05]">
            <Button size="sm" variant={c.running ? 'secondary' : 'primary'} icon={c.running ? Pause : Play} onClick={c.toggle} disabled={ended} ariaLabel={c.running ? 'Pause simulation' : 'Resume simulation'}>
              {c.running ? 'Pause' : 'Resume'}
            </Button>
            <span className="num w-[74px] text-center text-[14px] font-semibold text-ink" aria-live="off">
              {clockSec(t)}
            </span>
            <Segmented size="sm" label="Playback speed" value={c.rate} onChange={c.setRate} options={LIVE_SPEEDS.map((s) => ({ value: s.rate, label: s.label }))} />
            <Button size="sm" variant="ghost" icon={StepForward} onClick={() => c.step(5)} disabled={ended} title="Advance 5 simulated minutes">
              +5 min
            </Button>
            <Button
              size="sm"
              variant="ghost"
              icon={RotateCcw}
              onClick={() => {
                live.reset();
                toast.push({ tone: 'info', title: 'Live day reset', message: `Clock restored to ${clock(scenario.startTime)}, injected emergencies cleared.` });
              }}
            >
              Reset
            </Button>
          </div>
          <Button variant="danger" size="lg" icon={Plus} onClick={() => setModalOpen(true)} disabled={ended}>
            Register emergency
          </Button>
        </div>
      </div>

      <KpiCards k={kpis} remainingEta={clock(result.kpis.dayEnd)} />

      <div className="grid gap-5 lg:grid-cols-2">
        {machines.map((s) => (
          <MachineCard key={s.machine} state={s} patients={patients} t={t} />
        ))}
      </div>

      <div className="grid gap-5 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <PrepBayPanel items={prep.items} bays={prep.bays} t={t} roomMinutesSaved={roomMinutesSaved} waitingForBay={prep.waitingForBay} />
        </div>
        <div className="lg:col-span-7">
          <TransferPanel transfers={scenario.cohort.transfers} records={result.records} patients={patients} t={t} etaSync={scenario.config.etaSync} />
        </div>
      </div>

      <EventLog events={result.events} t={t} />

      <EmergencyModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        live={live}
        onConfirm={(type, machine, summary) => {
          const inj = live.injectEmergency(type, machine);
          setModalOpen(false);
          toast.push({
            tone: 'critical',
            title: `${inj.emergency.id} ${type} routed to ${machine}`,
            message: `Approved at ${clock(t)} · door-to-CT est. ${summary.doorToCT.toFixed(1)} min · ${summary.affected} queued patient${summary.affected === 1 ? '' : 's'} re-timed (avg +${summary.avgDelay.toFixed(1)} min).`,
          });
        }}
      />
    </div>
  );
}

export const LiveOrchestrator = memo(LiveOrchestratorView);
