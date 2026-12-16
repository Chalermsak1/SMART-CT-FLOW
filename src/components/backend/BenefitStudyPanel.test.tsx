import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { BenefitMetricSummary, BenefitSection, BenefitStudy } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { BenefitStudyPanel } from './BenefitStudyPanel';

const METRICS = {
  avg_door_to_ct_min: { label: 'Emergency door-to-CT', unit: 'min', lower_is_better: true },
  avg_wait_min: { label: 'Average wait', unit: 'min', lower_is_better: true },
  overtime_min: { label: 'Overtime after 20:00', unit: 'min', lower_is_better: true },
};

const m = (base: number, smart: number, lo: number, hi: number, better: number): BenefitMetricSummary => ({
  n: 200, baseline_mean: base, smart_mean: smart, diff_mean: smart - base, diff_ci95: [lo, hi], daily_p10: lo - 2, daily_p50: smart - base, daily_p90: hi + 2,
  better_share: better, worse_share: 1 - better, pct_change: null, pct_ci95: null,
});

const section = (label: string, waitDiff: number): BenefitSection => ({
  label,
  description: `${label} description`,
  summary: {
    strong: { avg_door_to_ct_min: m(11.7, 10.5, -1.6, -1.0, 0.71), avg_wait_min: m(11.4, 11.4 + waitDiff, waitDiff - 1, waitDiff + 1, waitDiff < 0 ? 0.89 : 0.02), overtime_min: m(36.3, 0, -44.2, -29.2, 0.52) },
    typical: { avg_door_to_ct_min: m(27, 10.5, -16.9, -16.2, 1), avg_wait_min: m(55.5, 8.1, -49.4, -45.4, 1), overtime_min: m(140.2, 0, -149.7, -130.8, 1) },
  },
  coverage: { duration_n: 1000, duration_p80: 0.69, duration_p90: 0.84, eta_n: 50, eta_p80: 0.71, eta_p90: 0.92 },
  daily_diff: {
    strong: { avg_door_to_ct_min: [-1, -2, 0.5, -1.5], avg_wait_min: [-3, -4, 1, -5], overtime_min: [0, -40, -60, 0] },
    typical: { avg_door_to_ct_min: [-16, -17, -16.5, -16], avg_wait_min: [-47, -48, -46, -45], overtime_min: [-140, -130, -150, -120] },
  },
});

const study = (source: 'stored' | 'live' = 'stored', seeds: [number, number] = [1, 200]): BenefitStudy => ({
  meta: {
    source, days: seeds[1] - seeds[0] + 1, seeds, simulated_days: 1200, elapsed_s: 14.4, unserved_total: 0, synthetic_profile: 'empirical', synthetic_profile_current: 'empirical',
    metrics: METRICS,
    baselines: {
      strong: { label: 'Strong traditional department (no software)', slot_min: 15, triage_min: 12, transport_min: 4, direct_to_ct: true, prep_bay: true, idle_room_helps: true, transfer_preregistered: true, manual_replan_on_downtime: true, downtime_react_min: 15 },
      typical: { label: 'Typical traditional department', slot_min: 15, triage_min: 12, transport_min: 4, direct_to_ct: false, prep_bay: false, idle_room_helps: false, transfer_preregistered: false, manual_replan_on_downtime: false, downtime_react_min: 15 },
    },
  },
  scenarios: { normal: section('Normal day', -3.2), high_volume: section('High volume', 15.7) },
  sensitivity: { '1.2': { ...section('Durations 20% longer than predicted', 8.5), bias: 1.2 } },
});

describe('BenefitStudyPanel', () => {
  it('leads with the conservative comparison and its 95% interval', async () => {
    vi.spyOn(api, 'benefit').mockResolvedValue(study());
    renderWithBackend(<BenefitStudyPanel />);
    const tile = await screen.findByRole('group', { name: 'Emergency door-to-CT' });
    expect(tile.textContent).toMatch(/−1\.2\s*min/);
    expect(tile.textContent).toMatch(/95% CI −1\.6 to −1\.0/);
    expect(tile.textContent).toMatch(/better on 71% of 200 days/);
    expect((screen.getByRole('radio', { name: /Strong traditional/ }) as HTMLElement).getAttribute('aria-checked')).toBe('true');
    // the strong department is credited with what needs no software, emergency protocol and transfer registration included
    expect(screen.getByText(/sends pre-alerted emergencies straight to CT as fast as the software does/)).toBeTruthy();
    expect(screen.getByText(/registers transfers from the referral call/)).toBeTruthy();
  });

  it('splits the gain over a typical department into process changes and the software', async () => {
    vi.spyOn(api, 'benefit').mockResolvedValue(study());
    renderWithBackend(<BenefitStudyPanel />);
    const table = await screen.findByRole('table', { name: /Where the gain over a typical department comes from/ });
    const row = (label: string) => within(table).getByRole('row', { name: new RegExp(label) }).textContent ?? '';
    // typical 27.0 -> strong 11.7 (process: -15.3) -> smart 10.5 (software: -1.2, 95% CI -1.6 to -1.0)
    expect(row('Emergency door-to-CT')).toMatch(/27\.0.*−15\.3.*−1\.2.*−1\.6 to −1\.0.*10\.5/);
    fireEvent.click(screen.getByRole('radio', { name: 'High volume' }));
    const wait = within(screen.getByRole('table', { name: /Where the gain over a typical department comes from/ })).getByRole('row', { name: /Average wait/ });
    expect(wait.textContent).toMatch(/−44\.1.*\+15\.7.*worse/);
  });

  it('says plainly when smart is worse, and switches scenario and baseline', async () => {
    vi.spyOn(api, 'benefit').mockResolvedValue(study());
    renderWithBackend(<BenefitStudyPanel />);
    fireEvent.click(await screen.findByRole('radio', { name: 'High volume' }));
    const wait = screen.getByRole('group', { name: 'Average wait' });
    expect(wait.textContent).toMatch(/\+15\.7\s*min/);
    expect(wait.textContent).toMatch(/worse/);
    fireEvent.click(screen.getByRole('radio', { name: /Typical traditional/ }));
    expect(screen.getByRole('group', { name: 'Average wait' }).textContent).toMatch(/−47\.4\s*min/);
  });

  it('shows how often the prediction ranges held against their targets', async () => {
    vi.spyOn(api, 'benefit').mockResolvedValue(study());
    renderWithBackend(<BenefitStudyPanel />);
    const list = await screen.findByRole('list', { name: 'How often predictions held' });
    const rows = within(list).getAllByRole('listitem').map((li) => li.textContent);
    expect(rows[0]).toMatch(/Duration P80.*69%.*target 80%.*below target/);
    expect(rows[3]).toMatch(/P90.*92%.*target 90%/);
    expect(rows[3]).not.toMatch(/below target/);
  });

  it('re-runs on fresh seeds for analysts and can go back to the stored study', async () => {
    vi.spyOn(api, 'benefit').mockResolvedValue(study());
    const rerun = vi.spyOn(api, 'rerunBenefit').mockResolvedValue(study('live', [5001, 5050]));
    renderWithBackend(<BenefitStudyPanel />, { perms: ['analytics:run'] });
    fireEvent.click(await screen.findByRole('button', { name: /Re-run on 50 new days/ }));
    await waitFor(() => expect(rerun).toHaveBeenCalledWith(50, expect.any(Number)));
    expect(await screen.findByText(/Fresh run · seeds 5001–5050/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Show the stored 200-day study/ }));
    expect(screen.queryByText(/Fresh run/)).toBeNull();
  });

  it('offers no re-run without analytics:run and reports a failed load', async () => {
    vi.spyOn(api, 'benefit').mockResolvedValue(study());
    const { unmount } = renderWithBackend(<BenefitStudyPanel />);
    await screen.findByRole('group', { name: 'Emergency door-to-CT' });
    expect(screen.queryByRole('button', { name: /Re-run/ })).toBeNull();
    unmount();
    vi.spyOn(api, 'benefit').mockRejectedValue(new ApiError(404, 'not_found', 'No stored benefit study'));
    renderWithBackend(<BenefitStudyPanel />);
    expect((await screen.findByRole('alert')).textContent).toMatch(/No stored benefit study/);
  });

  it('has no axe violations', async () => {
    vi.spyOn(api, 'benefit').mockResolvedValue(study());
    const { container } = renderWithBackend(<BenefitStudyPanel />, { perms: ['analytics:run'] });
    await screen.findByRole('group', { name: 'Emergency door-to-CT' });
    expect(await axeViolations(container)).toEqual([]);
  });
});
