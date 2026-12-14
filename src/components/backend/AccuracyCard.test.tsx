import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { AccuracyReport } from '../../api/types';
import { AccuracyCard } from './AccuracyCard';

const base: AccuracyReport = {
  n: 64,
  mae_p50_min: 1.84,
  coverage_p80: 0.797,
  coverage_p90: 0.906,
  targets: { p80: 0.8, p90: 0.9 },
  calibration: { model: 'baseline-components-fw-1.0', method: 'per-protocol median + conformal P80/P90 spread, refitted from completed scans', factors: { p80: 1.031, p90: 1.052 } },
  synthetic_holdout: { active_model: 'baseline-components-fw-1.0', active: { mae_p50: 1.77, coverage_p80: 0.8, coverage_p90: 0.9, n: 600 } },
};

const tile = (label: string) => screen.getByText(label).closest('div[data-tile]') as HTMLElement;

describe('AccuracyCard', () => {
  it('shows live coverage against its nominal target', () => {
    render(<AccuracyCard acc={base} />);
    const p80 = tile('P80 coverage');
    expect(within(p80).getByText('80%')).toBeTruthy();
    expect(within(p80).getByText('target 80%')).toBeTruthy();
    expect(within(p80).getByText('on target')).toBeTruthy();
    expect(within(tile('P90 coverage')).getByText('target 90%')).toBeTruthy();
  });

  it('flags ranges that are too narrow once there are enough completed scans', () => {
    render(<AccuracyCard acc={{ ...base, coverage_p80: 0.69 }} />);
    expect(within(tile('P80 coverage')).getByText('too narrow')).toBeTruthy();
    expect(within(tile('P90 coverage')).getByText('on target')).toBeTruthy();
  });

  it('does not judge coverage on a handful of scans', () => {
    render(<AccuracyCard acc={{ ...base, n: 12, coverage_p80: 0.5 }} />);
    expect(screen.queryByText('too narrow')).toBeNull();
    expect(screen.getAllByText('few scans yet')).toHaveLength(2);
  });

  it('explains how the active model is calibrated', () => {
    render(<AccuracyCard acc={base} />);
    expect(screen.getByText(/conformal P80\/P90 spread/)).toBeTruthy();
    expect(screen.getByText(/P80 ×1\.03 · P90 ×1\.05/)).toBeTruthy();
  });

  it('renders an empty state before any scan has completed', () => {
    render(<AccuracyCard acc={{ n: 0 }} />);
    expect(screen.getByText(/No completed scans yet/)).toBeTruthy();
  });
});
