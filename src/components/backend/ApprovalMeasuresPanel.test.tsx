import { screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { ApprovalMeasures } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { ApprovalMeasuresPanel } from './ApprovalMeasuresPanel';

const m: ApprovalMeasures = {
  service_day: '2026-12-21',
  by_kind: {
    baseline: { proposed: 1, approved: 1, rejected: 0, rolled_back: 0, expired: 0, waiting: 0, decision: { n: 1, median_min: 0, p90_min: 0 } },
    emergency: { proposed: 6, approved: 3, rejected: 1, rolled_back: 0, expired: 1, waiting: 1, decision: { n: 4, median_min: 2, p90_min: 4 } },
  },
  emergency_wait: { n: 6, median_min: 2.6, p90_min: 4.4, max_min: 5.2, over_limit: 2, limit_min: 3 },
  waiting_now: { n: 1, longest_min: 1.4 },
  escalations: 3,
  overrides: { proposed: 2, approved: 1 },
  decisions_by_role: { radiologist: { approved: 3, rejected: 1, rolled_back: 0 }, radiologic_technologist: { approved: 1, rejected: 0, rolled_back: 0 } },
  quick_approvals: { approved: 4, quick: 3, within_seconds: 10 },
};

afterEach(() => vi.restoreAllMocks());

describe('ApprovalMeasuresPanel', () => {
  it('reports the emergency waits, the outcome of each kind of proposal, overrides, quick approvals and who decided', async () => {
    vi.spyOn(api, 'approvalMeasures').mockResolvedValue(m);
    const { container } = renderWithBackend(<ApprovalMeasuresPanel />, { perms: ['analytics:run'] });
    expect(await screen.findByText('Emergency routing wait for a decision: median 3 min, longest 5 min (n = 6)')).toBeTruthy();
    expect(screen.getByText('Past the department limit of 3 min: 2 · alerts repeated: 3')).toBeTruthy();
    expect(screen.getByText('Waiting for approval now: 1 (longest 1 min)')).toBeTruthy();
    const row = screen.getByRole('row', { name: /^Emergency\b/ });
    expect(within(row).getAllByRole('cell').map((c) => c.textContent)).toEqual(['6', '3', '1', '1', '1']);
    expect(screen.getByText('Staff chose a different room from the software: proposed 2 · approved 1')).toBeTruthy();
    expect(screen.getByText(/Approved within 10 seconds of being proposed: 3 of 4/)).toBeTruthy();
    expect(screen.getByText('Radiologist: approved 3 · rejected 1 · rolled back 0')).toBeTruthy();
    expect(await axeViolations(container)).toEqual([]);
  });

  it('holds back the median when there are fewer than 5 decisions', async () => {
    vi.spyOn(api, 'approvalMeasures').mockResolvedValue({
      ...m,
      emergency_wait: { n: 2, median_min: 3, p90_min: 3.8, max_min: 4, over_limit: 1, limit_min: 3 },
      waiting_now: { n: 0, longest_min: null },
    });
    renderWithBackend(<ApprovalMeasuresPanel />, { perms: ['analytics:run'] });
    expect(await screen.findByText('Emergency routing wait for a decision: not enough decisions yet, longest 4 min (n = 2)')).toBeTruthy();
    expect(screen.getByText('No emergency routing is waiting for approval now.')).toBeTruthy();
  });

  it('is not shown without analytics:run', () => {
    const spy = vi.spyOn(api, 'approvalMeasures').mockResolvedValue(m);
    const { container } = renderWithBackend(<ApprovalMeasuresPanel />, { perms: ['clinical:read'] });
    expect(container.textContent).toBe('');
    expect(spy).not.toHaveBeenCalled();
  });
});
