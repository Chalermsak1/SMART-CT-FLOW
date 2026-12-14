import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { MachineSnapshot } from '../../api/types';
import { axeViolations } from '../../test/axe';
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

  it('downtime form passes axe: labelled fields, button names contain their visible text', async () => {
    const { container } = renderWithBackend(<MachineStatusControl m={machine('available')} />, { perms: ['machines:write'] });
    fireEvent.click(screen.getByRole('button', { name: 'Report downtime for CT-1' }));
    expect(await axeViolations(container)).toEqual([]);
    // WCAG 2.5.3 label in name (not evaluated by axe in jsdom): what is shown is what speech users say
    expect(screen.getByRole('button', { name: 'Mark CT-1 down' }).textContent?.trim()).toBe('Mark CT-1 down');
    fireEvent.change(screen.getByLabelText('Type'), { target: { value: 'maintenance' } });
    expect(screen.getByRole('button', { name: 'Mark CT-1 in maintenance' }).textContent?.trim()).toBe('Mark CT-1 in maintenance');
    expect(await axeViolations(container)).toEqual([]);
  });

  it('shows the machine in the "available" button text it is named by', () => {
    renderWithBackend(<MachineStatusControl m={machine('down')} />, { perms: ['machines:write'] });
    expect(screen.getByRole('button', { name: 'Mark CT-1 available' }).textContent?.trim()).toBe('Mark CT-1 available');
  });

  it('renders nothing for roles without machines:write', () => {
    const { container } = renderWithBackend(<MachineStatusControl m={machine('available')} />, { perms: [] });
    expect(container.innerHTML).toBe('');
  });
});
