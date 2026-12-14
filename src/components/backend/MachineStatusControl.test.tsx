import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { MachineSnapshot } from '../../api/types';
import { renderWithBackend } from '../../test/render';
import { MachineStatusControl } from './MachineStatusControl';

const machine = (status: MachineSnapshot['status']): MachineSnapshot => ({ id: 'CT-1', name: 'CT-1', status, row_version: 4, down_reason: status === 'available' ? null : 'tube cooling' }) as MachineSnapshot;

describe('MachineStatusControl', () => {
  it('reports downtime with a reason and expected duration, guarded by the machine row version', async () => {
    const set = vi.spyOn(api, 'setMachineStatus').mockResolvedValue({ proposed_plan: { version: 7 } });
    const { refresh, toasts } = renderWithBackend(<MachineStatusControl m={machine('available')} />, { perms: ['machines:write'] });
    fireEvent.click(screen.getByRole('button', { name: 'Report downtime for CT-1' }));
    const confirm = screen.getByRole('button', { name: 'Mark CT-1 down' });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText('Reason'), { target: { value: 'tube cooling' } });
    fireEvent.change(screen.getByLabelText('Expected duration'), { target: { value: '45' } });
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(set).toHaveBeenCalledWith('CT-1', { status: 'down', reason: 'tube cooling', expected_minutes: 45, expected_row_version: 4 }, expect.any(String)),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(toasts.at(-1)?.message).toMatch(/v7 awaiting approval/);
  });

  it('offers to bring a down machine back into service', async () => {
    const set = vi.spyOn(api, 'setMachineStatus').mockResolvedValue({ proposed_plan: null });
    renderWithBackend(<MachineStatusControl m={machine('down')} />, { perms: ['machines:write'] });
    fireEvent.click(screen.getByRole('button', { name: 'Mark CT-1 available' }));
    await waitFor(() => expect(set).toHaveBeenCalledWith('CT-1', { status: 'available', expected_row_version: 4 }, expect.any(String)));
  });

  it('renders nothing for roles without machines:write', () => {
    const { container } = renderWithBackend(<MachineStatusControl m={machine('available')} />, { perms: [] });
    expect(container.innerHTML).toBe('');
  });
});
