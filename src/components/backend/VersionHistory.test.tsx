import { fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { Page, PlanSummary } from '../../api/types';
import { renderWithBackend } from '../../test/render';
import { VersionHistory } from './VersionHistory';

const plan = (version: number, status: PlanSummary['status'], kind = 'reoptimize'): PlanSummary => ({
  id: version * 10,
  version,
  kind,
  status,
  reason: `reason v${version}`,
  service_day: '2026-12-14',
  based_on_version: version - 1,
  parent_plan_id: null,
  rollback_of_plan_id: null,
  emergency_case_id: null,
  created_at: '2026-12-14T13:30:00+07:00',
  sim_at: '2026-12-14T13:30:00+07:00',
  decided_at: '2026-12-14T13:32:00+07:00',
  content_hash: 'x',
  solver: {},
  changes: { affected_count: 3 } as PlanSummary['changes'],
  metrics: {},
});

const history: Page<PlanSummary> = { items: [plan(3, 'active'), plan(2, 'superseded', 'emergency'), plan(1, 'superseded', 'initial')], total: 3, limit: 20, offset: 0 };

describe('VersionHistory', () => {
  beforeEach(() => {
    vi.spyOn(api, 'plans').mockResolvedValue(history);
  });

  it('lists schedule versions newest first with their status', async () => {
    renderWithBackend(<VersionHistory activeVersion={3} />, { perms: ['scheduler:approve'] });
    const rows = await screen.findAllByRole('listitem');
    expect(rows.map((r) => r.textContent)).toEqual([expect.stringContaining('v3'), expect.stringContaining('v2'), expect.stringContaining('v1')]);
    expect(rows[0].textContent).toContain('active');
  });

  it('offers Restore only on superseded versions, and only to approvers', async () => {
    const { unmount } = renderWithBackend(<VersionHistory activeVersion={3} />, { perms: ['scheduler:approve'] });
    await screen.findByText('reason v2');
    expect(screen.getAllByRole('button', { name: /Restore/ })).toHaveLength(2);
    unmount();
    renderWithBackend(<VersionHistory activeVersion={3} />, { perms: [] });
    await screen.findByText('reason v2');
    expect(screen.queryAllByRole('button', { name: /Restore/ })).toHaveLength(0);
  });

  it('requires a reason, then restores against the active version', async () => {
    const rollback = vi.spyOn(api, 'rollbackPlan').mockResolvedValue(plan(4, 'active', 'rollback'));
    const { refresh, toasts } = renderWithBackend(<VersionHistory activeVersion={3} />, { perms: ['scheduler:approve'] });
    await screen.findByText('reason v2');
    fireEvent.click(screen.getByRole('button', { name: 'Restore v2' }));
    const confirm = screen.getByRole('button', { name: 'Confirm restore' });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'emergency plan caused delays' } });
    fireEvent.click(confirm);
    await waitFor(() => expect(rollback).toHaveBeenCalledWith(20, 3, 'emergency plan caused delays', expect.any(String)));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(toasts.at(-1)?.title).toMatch(/v2 restored as v4/);
  });

  it('shows the server explanation when a restore is refused', async () => {
    vi.spyOn(api, 'rollbackPlan').mockRejectedValue(new ApiError(409, 'conflict', 'rollback would unschedule emergencies that are still waiting: ER-002', {}));
    renderWithBackend(<VersionHistory activeVersion={3} />, { perms: ['scheduler:approve'] });
    await screen.findByText('reason v2');
    fireEvent.click(screen.getByRole('button', { name: 'Restore v2' }));
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'try restore' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm restore' }));
    expect(await screen.findByText(/would unschedule emergencies/)).toBeTruthy();
  });
});
