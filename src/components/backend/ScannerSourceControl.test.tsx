import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { MachineSnapshot } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { ScannerBadges, ScannerSourceControl } from './ScannerSourceControl';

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
