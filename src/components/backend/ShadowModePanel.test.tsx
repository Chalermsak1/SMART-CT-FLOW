import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { ShadowResult } from '../../api/types';
import { renderWithBackend } from '../../test/render';
import { ShadowModePanel } from './ShadowModePanel';

const live: ShadowResult = {
  id: 7,
  created_at: '2026-12-14T13:40:00+07:00',
  mode: 'live_snapshot',
  strategy: 'balanced',
  service_day: '2026-12-14',
  sim_at: '2026-12-14T13:40:00+07:00',
  base_plan_id: 3,
  config: { unstarted_exams: 53, machines: ['CT-1', 'CT-2'] },
  operational_metrics: {},
  shadow_metrics: {},
  comparison: {
    avg_wait_min: { operational: 11.32, shadow: 12.22, delta: 0.9 },
    p90_wait_min: { operational: 27.39, shadow: 24.4, delta: -2.99 },
    avg_door_to_ct_min: { operational: null, shadow: null, delta: null },
    throughput_per_hour: { operational: 4.78, shadow: 5.1, delta: 0.32 },
    schedule_disruption: { moved_machine: 23, shifted_5min: 28 },
  },
  events_replayed: 106,
  solver: { status: 'FEASIBLE', solve_ms: 2526.9, validation_errors: [] },
  committed: false,
  alternative_schedule_size: 53,
};

describe('ShadowModePanel', () => {
  beforeEach(() => {
    vi.spyOn(api, 'shadowResults').mockResolvedValue({ items: [], total: 0, limit: 5, offset: 0 });
  });

  it('runs a live shadow plan with the chosen strategy and compares it with the current schedule', async () => {
    const run = vi.spyOn(api, 'shadowRun').mockResolvedValue(live);
    renderWithBackend(<ShadowModePanel activeVersion={3} />, { perms: ['shadow:run'] });
    fireEvent.click(screen.getByRole('radio', { name: 'Patient-first' }));
    fireEvent.click(screen.getByRole('button', { name: /Run shadow/ }));
    await waitFor(() => expect(run).toHaveBeenCalledWith({ mode: 'live_snapshot', strategy: 'patient_first' }));
    const table = await screen.findByRole('table');
    expect(within(table).getByText('Current schedule')).toBeTruthy();
    const p90 = within(table).getByText('P90 wait').closest('tr')!;
    expect(p90.textContent).toContain('27.4');
    expect(p90.textContent).toContain('24.4');
    expect(p90.getAttribute('data-direction')).toBe('better');
    expect(within(table).getByText('Average wait').closest('tr')!.getAttribute('data-direction')).toBe('worse');
    expect(within(table).getByText('Throughput').closest('tr')!.getAttribute('data-direction')).toBe('better');
  });

  it('states that nothing was committed and the active schedule is unchanged', async () => {
    vi.spyOn(api, 'shadowRun').mockResolvedValue(live);
    renderWithBackend(<ShadowModePanel activeVersion={3} />, { perms: ['shadow:run'] });
    fireEvent.click(screen.getByRole('button', { name: /Run shadow/ }));
    expect(await screen.findByText(/Not committed/)).toBeTruthy();
    expect(screen.getByText(/active schedule v3 unchanged/i)).toBeTruthy();
  });

  it('labels a full-day replay as traditional versus smart on the same cohort', async () => {
    const replay: ShadowResult = { ...live, id: 8, mode: 'day_replay', strategy: 'traditional_vs_ai', config: { patients: 95, fingerprint: 'C00F11CCCBA5' } };
    const run = vi.spyOn(api, 'shadowRun').mockResolvedValue(replay);
    renderWithBackend(<ShadowModePanel activeVersion={3} />, { perms: ['shadow:run'] });
    fireEvent.click(screen.getByRole('radio', { name: 'Full-day replay' }));
    fireEvent.click(screen.getByRole('button', { name: /Run shadow/ }));
    await waitFor(() => expect(run).toHaveBeenCalledWith({ mode: 'day_replay', prep_bay: true, lane_splitting: true, eta_sync: true }));
    const table = await screen.findByRole('table');
    expect(within(table).getByText('Traditional')).toBeTruthy();
    expect(screen.getByText(/C00F11CCCBA5/)).toBeTruthy();
  });

  it('lets roles without shadow:run see past runs but not start one', async () => {
    vi.spyOn(api, 'shadowResults').mockResolvedValue({ items: [live], total: 1, limit: 5, offset: 0 });
    renderWithBackend(<ShadowModePanel activeVersion={3} />, { perms: [] });
    expect(((await screen.findByRole('button', { name: /Run shadow/ })) as HTMLButtonElement).disabled).toBe(true);
    expect(await screen.findByRole('table')).toBeTruthy();
  });

  it('shows the server error when a run fails', async () => {
    vi.spyOn(api, 'shadowRun').mockRejectedValue(new ApiError(503, 'unavailable', 'optimizer busy', {}));
    renderWithBackend(<ShadowModePanel activeVersion={3} />, { perms: ['shadow:run'] });
    fireEvent.click(screen.getByRole('button', { name: /Run shadow/ }));
    expect(await screen.findByText(/optimizer busy/)).toBeTruthy();
  });
});
