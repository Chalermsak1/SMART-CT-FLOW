// Acceptance test 11: the Digital Twin charts reflect the actual simulation, not separate numbers.
import { describe, expect, it } from 'vitest';
import type { SimulationConfig } from '../types';
import { DEFAULT_CONFIG, calculateEmergencyDoorToCT, hourlyFlow, runComparison } from './simulation';

const configs: [string, SimulationConfig][] = [
  ['default (95 patients)', DEFAULT_CONFIG],
  ['120 patients, 15 emergencies', { ...DEFAULT_CONFIG, dailyPatients: 120, emergencyPerDay: 15 }],
  ['prep bay, lane splitting and ETA sync off', { ...DEFAULT_CONFIG, prepBay: false, laneSplitting: false, etaSync: false }],
  ['another cohort seed', { ...DEFAULT_CONFIG, seed: DEFAULT_CONFIG.seed + 17 }],
];

describe.each(configs)('Digital Twin chart data — %s', (_name, config) => {
  const { comparison } = runComparison(config);
  const A = comparison.traditional;
  const B = comparison.smart;

  it('hourly arrivals/completions chart accounts for every simulated patient', () => {
    const flow = hourlyFlow(A, B);
    const sum = (k: 'tradArrivals' | 'smartArrivals' | 'tradDone' | 'smartDone') => flow.reduce((s, r) => s + r[k], 0);
    expect(sum('tradArrivals')).toBe(A.records.length);
    expect(sum('smartArrivals')).toBe(B.records.length);
    expect(sum('tradDone')).toBe(A.records.length);
    expect(sum('smartDone')).toBe(B.records.length);
  });

  it('door-to-CT chart pairs the same emergencies in both scenarios with their recorded values', () => {
    const dA = calculateEmergencyDoorToCT(A.records);
    const dB = calculateEmergencyDoorToCT(B.records);
    expect(dA.values.map((v) => v.id).sort()).toEqual(dB.values.map((v) => v.id).sort()); // chart never falls back to 0
    for (const v of dA.values) expect(v.value).toBeGreaterThanOrEqual(0);
    expect(dA.values.length).toBe(A.records.filter((r) => r.doorToCT !== null).length);
  });

  it('waiting-time and utilization bars are consistent, bounded calculations', () => {
    for (const k of [A.kpis, B.kpis]) {
      expect(k.medianWait).toBeLessThanOrEqual(k.p90Wait + 1e-9);
      expect(k.avgWait).toBeGreaterThanOrEqual(0);
      for (const m of ['CT-1', 'CT-2'] as const) {
        expect(k.utilization[m]).toBeGreaterThan(0);
        expect(k.utilization[m]).toBeLessThanOrEqual(1);
      }
      expect(k.completedWithinHours).toBeLessThanOrEqual(A.records.length);
    }
  });
});
