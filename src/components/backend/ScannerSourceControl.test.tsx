import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { MachineSnapshot } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { RoomFreeControl, ScannerBadges, ScannerSourceControl } from './ScannerSourceControl';

const machine = (source: 'simulation' | 'modality', unscheduled = false): MachineSnapshot =>
  ({ id: 'CT-2', name: 'CT-2', status: 'available', row_version: 3, scanner: { ae_title: 'CT2', progress_source: source, unscheduled_in_progress: unscheduled } }) as MachineSnapshot;
const on = { listening: true, ae_title: 'SMARTCT', port: 11112 };
const off = { ...on, listening: false };

describe('ScannerSourceControl', () => {
  it('hands a simulated room to its scanner after confirmation', async () => {
    const set = vi.spyOn(api, 'setProgressSource').mockResolvedValue({ machine: {} });
    const { refresh, toasts } = renderWithBackend(<ScannerSourceControl m={machine('simulation')} dicom={on} />, { perms: ['machines:write'] });
    fireEvent.click(screen.getByRole('button', { name: 'Drive CT-2 from its scanner' }));
    expect(screen.getByText(/only CT2's DICOM reports/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Hand CT-2 to its scanner' }));
    await waitFor(() => expect(set).toHaveBeenCalledWith('CT-2', 'modality'));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(toasts.at(-1)?.title).toMatch(/CT-2 now follows its scanner/);
  });

  it('returns a scanner-driven room to the simulation, showing a refusal inline', async () => {
    vi.spyOn(api, 'setProgressSource').mockRejectedValue(new ApiError(409, 'conflict', 'CT-2 has a procedure in progress on the scanner'));
    renderWithBackend(<ScannerSourceControl m={machine('modality')} dicom={on} />, { perms: ['machines:write'] });
    fireEvent.click(screen.getByRole('button', { name: 'Return CT-2 to the simulation' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/procedure in progress/);
  });

  it('offers no hand-over while the gateway is off, but still lets a room go back', () => {
    renderWithBackend(<ScannerSourceControl m={machine('simulation')} dicom={off} />, { perms: ['machines:write'] });
    expect(screen.queryByRole('button', { name: /Drive CT-2/ })).toBeNull();
    renderWithBackend(<ScannerSourceControl m={machine('modality')} dicom={off} />, { perms: ['machines:write'] });
    expect(screen.getByRole('button', { name: 'Return CT-2 to the simulation' })).toBeTruthy();
  });

  it('renders nothing for roles without machines:write, or without scanner data', () => {
    const a = renderWithBackend(<ScannerSourceControl m={machine('simulation')} dicom={on} />, { perms: [] });
    expect(a.container.innerHTML).toBe('');
    const b = renderWithBackend(<ScannerSourceControl m={{ ...machine('simulation'), scanner: undefined }} dicom={on} />, { perms: ['machines:write'] });
    expect(b.container.innerHTML).toBe('');
  });

  it('confirmation passes axe, and the button names contain their visible text', async () => {
    const { container } = renderWithBackend(<ScannerSourceControl m={machine('simulation')} dicom={on} />, { perms: ['machines:write'] });
    fireEvent.click(screen.getByRole('button', { name: 'Drive CT-2 from its scanner' }));
    expect(await axeViolations(container)).toEqual([]);
    expect(screen.getByRole('button', { name: 'Hand CT-2 to its scanner' }).textContent?.trim()).toBe('Hand CT-2 to its scanner');
  });
});

describe('ScannerBadges', () => {
  it('marks a scanner-driven room, an unscheduled scan and an offline gateway', () => {
    renderWithBackend(<ScannerBadges m={machine('modality', true)} dicom={off} />, { perms: [] });
    expect(screen.getByText('Scanner-driven · CT2')).toBeTruthy();
    expect(screen.getByText('Unscheduled scan')).toBeTruthy();
    expect(screen.getByText('DICOM gateway offline')).toBeTruthy();
  });

  it('shows nothing for a simulated room', () => {
    const { container } = renderWithBackend(<ScannerBadges m={machine('simulation')} dicom={on} />, { perms: [] });
    expect(container.innerHTML).toBe('');
  });
});

describe('RoomFreeControl', () => {
  const stuck = (overdue: number | null, kind: 'session' | 'unscheduled' = 'session'): MachineSnapshot =>
    ({
      ...machine('modality', kind === 'unscheduled'),
      scanner: {
        ae_title: 'CT2', progress_source: 'modality', unscheduled_in_progress: kind === 'unscheduled', overdue_min: overdue,
        release: kind === 'session' ? { kind, exam_id: 42, pseudo_id: 'PX-AB12', since: 600 } : { kind, exam_id: null, pseudo_id: null, since: 600 },
      },
    }) as MachineSnapshot;

  it('asks staff to check an overdue scanner and releases the room as scanned', async () => {
    const rel = vi.spyOn(api, 'releaseRoom').mockResolvedValue({ released: 'PX-AB12 recorded as scanned' });
    const { refresh, toasts, container } = renderWithBackend(<RoomFreeControl m={stuck(12)} />, { perms: ['machines:write'] });
    expect(screen.getByRole('status').textContent).toMatch(/CT2 has not reported the end of PX-AB12's scan.*started 10:00.*12 min past/);
    fireEvent.click(screen.getByRole('button', { name: 'Room free on CT-2' }));
    expect(await axeViolations(container)).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Scan done — room free' }));
    await waitFor(() => expect(rel).toHaveBeenCalledWith('CT-2', 42, 'scanned'));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(toasts.at(-1)?.title).toBe('CT-2 is free');
  });

  it('sends an unscanned patient back to the queue', async () => {
    const rel = vi.spyOn(api, 'releaseRoom').mockResolvedValue({ released: 'back in the queue' });
    renderWithBackend(<RoomFreeControl m={stuck(null)} />, { perms: ['machines:write'] });
    expect(screen.queryByRole('status')).toBeNull(); // not overdue: only the button
    fireEvent.click(screen.getByRole('button', { name: 'Room free on CT-2' }));
    fireEvent.click(screen.getByRole('button', { name: 'Left unscanned — back to the queue' }));
    await waitFor(() => expect(rel).toHaveBeenCalledWith('CT-2', 42, 'not_scanned'));
  });

  it('ends an unscheduled procedure, and shows a refusal inline', async () => {
    vi.spyOn(api, 'releaseRoom').mockRejectedValue(new ApiError(409, 'conflict', 'CT-2 has changed since you looked'));
    renderWithBackend(<RoomFreeControl m={stuck(5, 'unscheduled')} />, { perms: ['machines:write'] });
    fireEvent.click(screen.getByRole('button', { name: 'Room free on CT-2' }));
    expect(screen.queryByRole('button', { name: /Left unscanned/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Procedure ended — room free' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/changed since you looked/);
  });

  it('shows nothing without an open procedure or without machines:write', () => {
    const a = renderWithBackend(<RoomFreeControl m={machine('modality')} />, { perms: ['machines:write'] });
    expect(a.container.innerHTML).toBe('');
    const b = renderWithBackend(<RoomFreeControl m={stuck(12)} />, { perms: [] });
    expect(b.container.textContent).toMatch(/has not reported the end/); // everyone sees the warning
    expect(screen.queryByRole('button', { name: 'Room free on CT-2' })).toBeNull();
  });
});
