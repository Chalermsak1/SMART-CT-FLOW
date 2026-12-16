import { Loader, Pause, Play, Plus, RotateCcw, ServerCrash, StepForward } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { ApiError, api } from '../../api/client';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { BACKEND_SPEEDS, toSimEvents, useSimMinute } from '../../lib/backendView';
import { clockSec } from '../../lib/format';
import { EventLog } from '../dashboard/EventLog';
import { Button, Card, Segmented, SyntheticTag } from '../layout/primitives';
import { BackendEmergencyModal } from './BackendEmergencyModal';
import { BackendMachineCard } from './BackendMachineCard';
import { EmergencyBoard } from './EmergencyBoard';
import { ApprovalsPanel, BackendKpis, BackendPrepPanel, BackendTransferPanel } from './BackendPanels';

const SCENARIO_LABEL: Record<string, string> = {
  normal: 'Normal day',
  high_volume: 'High volume',
  uneven: 'Uneven arrivals',
  emergency_case1: 'Emergency · Case 1',
  emergency_case2: 'Emergency · Case 2',
  multi_emergency: 'Multiple emergencies',
  delayed_transfer: 'Delayed transfer',
  machine_downtime: 'Machine downtime',
  shadow: 'Shadow mode',
};

export function BackendLive() {
  const be = useBackend();
  const toast = useToast();
  const snap = be.snapshot;
  const t = useSimMinute(snap, be.receivedAt);
  const [modal, setModal] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [scenarios, setScenarios] = useState<Record<string, { description: string; patients: number }>>({});
  const [scenarioPick, setScenario] = useState<string | null>(null);
  const scenario = scenarioPick ?? snap?.clock.scenario ?? 'normal';
  const canControl = be.can('simulation:control');
  const events = useMemo(() => (snap ? toSimEvents(snap.events) : []), [snap]);

  useEffect(() => {
    api.scenarios().then(setScenarios, () => undefined);
  }, []);

  const control = async (label: string, fn: () => Promise<unknown>, done?: string) => {
    setBusy(label);
    try {
      await fn();
      await be.refresh();
      if (done) toast.push({ tone: 'info', title: done });
    } catch (e) {
      toast.push({ tone: 'warning', title: `${label} failed`, message: e instanceof ApiError ? e.message : 'Unexpected error' });
    } finally {
      setBusy(null);
    }
  };

  if (!snap)
    return (
      <Card className="flex flex-col items-center justify-center gap-3 p-16 text-center">
        {be.error ? <ServerCrash className="h-7 w-7 text-warning" aria-hidden /> : <Loader className="h-6 w-6 animate-spin text-primary" aria-hidden />}
        <div className="text-[15px] font-semibold text-ink">{be.error ? 'Cannot load live operations' : 'Loading live operations…'}</div>
        {be.error && <p className="max-w-md text-[13px] text-muted">{be.error}</p>}
        {be.error && (
          <div className="flex gap-2">
            <Button variant="primary" onClick={() => void be.refresh()}>
              Retry
            </Button>
            <Button variant="secondary" onClick={be.useDemo}>
              Use offline demo
            </Button>
          </div>
        )}
      </Card>
    );

  const c = snap.clock;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[26px] font-semibold tracking-[-0.025em] text-ink">Live Orchestrator</h1>
            <SyntheticTag>
              Server · {SCENARIO_LABEL[c.scenario] ?? c.scenario} · seed {c.seed}
            </SyntheticTag>
          </div>
          <p className="mt-0.5 text-[13.5px] text-muted">
            <span className="thai">หน้าจอควบคุมหน้างาน</span> · {c.service_day} · {snap.kpis.total_scheduled} patients, 2 CT machines · approved schedule v{snap.schedule.active_version}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canControl && (
            <div className="flex flex-wrap items-center gap-2 rounded-[13px] bg-white px-2 py-1.5 shadow-(--shadow-card) ring-1 ring-black/[0.05]">
              <Button size="sm" variant={c.running ? 'secondary' : 'primary'} icon={c.running ? Pause : Play} disabled={!!busy} onClick={() => void control(c.running ? 'Pause' : 'Resume', c.running ? api.simPause : api.simStart)} ariaLabel={c.running ? 'Pause simulation' : 'Resume simulation'}>
                {c.running ? 'Pause' : 'Resume'}
              </Button>
              <span className="num w-[74px] text-center text-[14px] font-semibold text-ink" aria-live="off">
                {clockSec(t)}
              </span>
              <Segmented size="sm" label="Simulation speed" value={c.speed} onChange={(v) => void control('Speed', () => api.simSpeed(v))} options={BACKEND_SPEEDS.map((s) => ({ value: s.speed, label: s.label }))} />
              <Button size="sm" variant="ghost" icon={StepForward} disabled={!!busy} onClick={() => void control('Advance', () => api.simAdvance(5))} title="Advance 5 simulated minutes">
                +5 min
              </Button>
              <select
                aria-label="Scenario"
                value={scenario}
                onChange={(e) => setScenario(e.target.value)}
                className="h-8 rounded-[9px] bg-black/[0.04] px-2 text-[12.5px] font-medium text-ink outline-none focus:ring-2 focus:ring-primary/40"
                title={scenarios[scenario]?.description}
              >
                {(Object.keys(scenarios).length ? Object.keys(scenarios) : Object.keys(SCENARIO_LABEL)).map((k) => (
                  <option key={k} value={k}>
                    {SCENARIO_LABEL[k] ?? k}
                  </option>
                ))}
              </select>
              <Button size="sm" variant="ghost" icon={busy === 'Reset' ? Loader : RotateCcw} disabled={!!busy} onClick={() => void control('Reset', () => api.simReset(scenario), `Scenario “${SCENARIO_LABEL[scenario] ?? scenario}” loaded`).then(() => setScenario(null))}>
                Reset
              </Button>
            </div>
          )}
          <Button variant="danger" size="lg" icon={Plus} onClick={() => setModal(true)} disabled={!be.can('emergency:create')} title={be.can('emergency:create') ? undefined : 'Your role cannot register emergencies'}>
            Inject Emergency
          </Button>
        </div>
      </div>

      {(be.socket !== 'open' || be.error) && (
        <div role="status" className="flex flex-wrap items-center gap-2 rounded-2xl bg-amber-50 px-4 py-2.5 text-[12.5px] text-amber-900 ring-1 ring-inset ring-amber-600/15">
          <ServerCrash className="h-4 w-4" aria-hidden />
          {be.error ? `Server unreachable — showing the last received state (${c.label}). Retrying automatically.` : `Real-time channel ${be.socket}; refreshing every 5 s.`}
          <button type="button" className="ml-auto font-semibold underline-offset-2 hover:underline" onClick={be.useDemo}>
            Switch to offline demo
          </button>
        </div>
      )}

      <BackendKpis k={snap.kpis} />

      <div className="grid gap-5 lg:grid-cols-2">
        {snap.machines.map((m) => (
          <BackendMachineCard key={m.id} m={m} queue={snap.queue[m.id] ?? []} utilization={snap.kpis.utilization[m.id] ?? 0} t={t} dicom={snap.dicom} />
        ))}
      </div>

      <EmergencyBoard snap={snap} t={t} />

      <div className="grid gap-5 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <ApprovalsPanel snap={snap} />
        </div>
        <div className="lg:col-span-7">
          <BackendTransferPanel snap={snap} t={t} />
        </div>
      </div>

      <div className="grid gap-5 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <BackendPrepPanel snap={snap} t={t} />
        </div>
        <div className="lg:col-span-7">
          <EventLog events={events} t={t + 1} subtitle="Operational events recorded by the server (audit-backed), newest first." />
        </div>
      </div>

      <BackendEmergencyModal open={modal} onClose={() => setModal(false)} />
    </div>
  );
}
