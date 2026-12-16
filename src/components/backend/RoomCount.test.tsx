import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { api } from '../../api/client';
import type { Kpis, Snapshot } from '../../api/types';
import { renderWithBackend } from '../../test/render';
import { BackendKpis } from './BackendPanels';
import { DurationCard } from './ServerPredictions';

const kpis: Kpis = {
  total_scheduled: 95, completed: 20, remaining: 75, in_progress: 3, emergencies_total: 1, emergencies_completed: 1,
  emergencies_pending_approval: 0, avg_wait_min: 8, p90_wait_min: 19, avg_door_to_ct_min: 12,
  utilization: { 'CT-1': 0.71, 'CT-2': 0.83, 'CT-3': 0.42 }, throughput_per_hour: 9.5, bottleneck: null, est_finish: 1150,
};

describe('a department with three CT rooms', () => {
  it('shows the utilisation of every room the server reports', () => {
    render(<BackendKpis k={kpis} />);
    for (const [id, v] of [['CT-1', '71%'], ['CT-2', '83%'], ['CT-3', '42%']]) {
      expect(screen.getByRole('progressbar', { name: `${id} utilization` })).toBeTruthy();
      expect(screen.getByText(v)).toBeTruthy();
    }
  });

  it('offers every room in the prediction card', () => {
    vi.spyOn(api, 'predictDuration').mockResolvedValue(new Promise(() => {}) as never);
    const snapshot = { machines: [{ id: 'CT-1' }, { id: 'CT-2' }, { id: 'CT-3' }] } as unknown as Snapshot;
    renderWithBackend(<DurationCard />, { backend: { snapshot } });
    const picker = screen.getByRole('radiogroup', { name: 'Scanner' });
    expect(within(picker).getAllByRole('radio').map((r) => r.textContent)).toEqual(['CT-1', 'CT-2', 'CT-3']);
  });
});
