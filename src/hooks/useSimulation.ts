import { useCallback, useMemo, useState } from 'react';
import {
  DAY_START,
  DEFAULT_CONFIG,
  DEFAULT_SEED,
  createInjectedEmergency,
  createLiveScenario,
  generateInsights,
  hourlyFlow,
  runComparison,
  simulateDailyOperations,
} from '../data/simulation';
import { nextSeed } from '../lib/format';
import type { EmergencyType, InjectedEmergency, MachineId, SimulationConfig } from '../types';
import { useLiveClock } from './useLiveClock';

// ── Live Orchestrator ───────────────────────────────────────────────────────

export const LIVE_SPEEDS = [
  { label: '1×', rate: 1 / 60 },
  { label: '10×', rate: 10 / 60 },
  { label: '60×', rate: 1 },
  { label: '300×', rate: 5 },
];
export const LIVE_DEFAULT_RATE = 10 / 60;

export function useLiveOrchestrator() {
  const scenario = useMemo(() => createLiveScenario(DEFAULT_SEED), []);
  const [injected, setInjected] = useState<InjectedEmergency[]>([]);

  const result = useMemo(() => simulateDailyOperations(scenario.cohort, 'smart', scenario.config, injected), [scenario, injected]);
  // Same cohort under the traditional policy — used as the live baseline.
  const baseline = useMemo(() => simulateDailyOperations(scenario.cohort, 'traditional', scenario.config), [scenario]);
  const patients = useMemo(
    () => new Map([...scenario.cohort.patients, ...injected.map((i) => i.patient)].map((p) => [p.id, p])),
    [scenario, injected],
  );
  const endTime = result.kpis.dayEnd + 10;
  const clock = useLiveClock({ initial: scenario.startTime, rate: LIVE_DEFAULT_RATE, max: endTime, autoplay: true });

  const injectEmergency = useCallback(
    (type: EmergencyType, machine: MachineId) => {
      const inj = createInjectedEmergency(clock.time, type, machine, injected.length, scenario.cohort.seed);
      setInjected((prev) => [...prev, inj]);
      return inj;
    },
    [clock.time, injected.length, scenario],
  );

  const { reset: resetClock, setRate, play } = clock;
  const reset = useCallback(() => {
    setInjected([]);
    resetClock(scenario.startTime);
    setRate(LIVE_DEFAULT_RATE);
    play();
  }, [resetClock, setRate, play, scenario.startTime]);

  return { scenario, injected, result, baseline, patients, clock, endTime, injectEmergency, reset };
}

export type LiveOrchestratorState = ReturnType<typeof useLiveOrchestrator>;

// ── Digital Twin ────────────────────────────────────────────────────────────

export const TWIN_SPEEDS = [
  { label: '15 min/s', rate: 15 },
  { label: '30 min/s', rate: 30 },
  { label: '60 min/s', rate: 60 },
];
export const TWIN_START = DAY_START - 45;
export type TwinStatus = 'ready' | 'running' | 'paused' | 'complete';

export function useDigitalTwin() {
  const [config, setConfig] = useState<SimulationConfig>(DEFAULT_CONFIG);
  const { cohort, comparison } = useMemo(() => runComparison(config), [config]);
  const end = Math.max(comparison.traditional.kpis.dayEnd, comparison.smart.kpis.dayEnd) + 5;
  const clock = useLiveClock({ initial: TWIN_START, rate: 30, max: end });
  const [completeFlag, setComplete] = useState(true);
  // Playback reaching the end of the longer scenario also counts as complete.
  const complete = completeFlag || (!clock.running && clock.time >= end);

  const status: TwinStatus = complete ? 'complete' : clock.running ? 'running' : clock.time <= TWIN_START ? 'ready' : 'paused';
  const playhead = complete ? end : clock.time;

  const { reset: resetClock, play, pause, step: stepClock, setRate } = clock;

  const run = useCallback(() => {
    if (complete) {
      resetClock(TWIN_START);
      setComplete(false);
    }
    play();
  }, [complete, resetClock, play]);

  const step = useCallback(() => {
    pause();
    if (complete) {
      resetClock(TWIN_START + 15);
      setComplete(false);
    } else stepClock(15);
  }, [complete, pause, resetClock, stepClock]);

  const reset = useCallback(() => {
    pause();
    setComplete(true);
    setRate(30);
    setConfig(DEFAULT_CONFIG);
  }, [pause, setRate]);

  // Keep the "full day" view sticky when inputs change after playback finished.
  const newCohort = useCallback(() => {
    if (complete) setComplete(true);
    setConfig((c) => ({ ...c, seed: nextSeed(c.seed) }));
  }, [complete]);
  const update = useCallback(
    (patch: Partial<SimulationConfig>) => {
      if (complete) setComplete(true);
      setConfig((c) => ({ ...c, ...patch }));
    },
    [complete],
  );

  const insights = useMemo(() => generateInsights(comparison, cohort), [comparison, cohort]);
  const flow = useMemo(() => hourlyFlow(comparison.traditional, comparison.smart), [comparison]);

  return { config, cohort, comparison, insights, flow, status, playhead, end, rate: clock.rate, setRate, run, pause, step, reset, newCohort, update };
}

export type DigitalTwinState = ReturnType<typeof useDigitalTwin>;
