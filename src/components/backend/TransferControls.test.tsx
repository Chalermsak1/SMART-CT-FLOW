import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { TransferSnapshot } from '../../api/types';
import { renderWithBackend } from '../../test/render';
import { CaseProvider } from './CaseDialog';
import { NewReferralButton, TransferActions } from './TransferControls';

const tr = (status: TransferSnapshot['status']): TransferSnapshot =>
  ({
    id: 5,
    code: 'TR-005',
    status,
    urgency: 'urgent',
    exam_id: 50,
    pseudo_id: 'P-1',
    protocol: 'cta',
    contrast: true,
    referring: { id: 1, code: 'HOSP-A', name: 'Hospital A', x: 10, y: 20 },
    receiving: { id: 2, code: 'HOSP-B', name: 'Hospital B', x: 50, y: 50 },
    eta: 645,
  }) as TransferSnapshot;

describe('TransferActions', () => {
  it('requires a deciding physician name at the receiving hospital to accept, then walks through ready → depart → arrive', async () => {
    const accept = vi.spyOn(api, 'acceptTransfer').mockResolvedValue({});
    const ready = vi.spyOn(api, 'transferPatientReady').mockResolvedValue({});
    const depart = vi.spyOn(api, 'departTransfer').mockResolvedValue({});
    const arrive = vi.spyOn(api, 'arriveTransfer').mockResolvedValue({});
    const perms = ['transfers:write'];
    const receivingUser = { role: 'transfer_coordinator' as const, hospital: 'HOSP-B', hospital_role: 'receiving' as const };

    const a = renderWithBackend(<TransferActions tr={tr('requested')} nowMinute={620} />, { perms, user: receivingUser });
    fireEvent.click(screen.getByRole('button', { name: 'Accept transfer' }));
    const confirmBtn = screen.getByRole('button', { name: 'Confirm acceptance' }) as HTMLButtonElement;
    expect(confirmBtn.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Deciding physician/), { target: { value: 'Dr. Somchai (Neurology)' } });
    fireEvent.change(screen.getByLabelText(/Happened at/), { target: { value: '10:05' } });
    expect(confirmBtn.disabled).toBe(false);
    fireEvent.click(confirmBtn);
    await waitFor(() =>
      expect(accept).toHaveBeenCalledWith(5, {
        accepting_physician: 'Dr. Somchai (Neurology)',
        channel: 'phone',
        happened_at_minute: 605,
      }),
    );
    await waitFor(() => expect(a.refresh).toHaveBeenCalled());
    a.unmount();

    // Referring hospital coordinator never sees Accept transfer or Mark arrived.
    const refView = renderWithBackend(<TransferActions tr={tr('requested')} nowMinute={620} />, {
      perms,
      user: { role: 'transfer_coordinator', hospital: 'HOSP-A', hospital_role: 'referring' },
    });
    expect(screen.queryByRole('button', { name: 'Accept transfer' })).toBeNull();
    refView.unmount();

    const b = renderWithBackend(<TransferActions tr={tr('accepted')} nowMinute={620} />, { perms, user: receivingUser });
    fireEvent.click(screen.getByRole('button', { name: 'Patient ready' }));
    await waitFor(() => expect(ready).toHaveBeenCalledWith(5, undefined));
    b.unmount();

    const c = renderWithBackend(<TransferActions tr={tr('patient_ready')} nowMinute={620} />, { perms, user: receivingUser });
    expect(screen.queryByRole('button', { name: 'Patient ready' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Ambulance departed' }));
    await waitFor(() => expect(depart).toHaveBeenCalledWith(5, undefined));
    c.unmount();

    const d = renderWithBackend(<TransferActions tr={tr('departed')} nowMinute={635} />, { perms, user: receivingUser });
    fireEvent.click(screen.getByRole('button', { name: 'Mark arrived' }));
    await waitFor(() => expect(arrive).toHaveBeenCalledWith(5, undefined));
    d.unmount();
  });

  it('supports manual ETA update and cancellation with a required reason', async () => {
    const updateEta = vi.spyOn(api, 'updateTransferEta').mockResolvedValue({});
    const cancel = vi.spyOn(api, 'cancelTransfer').mockResolvedValue({});
    const perms = ['transfers:write'];

    const a = renderWithBackend(<TransferActions tr={tr('departed')} nowMinute={620} />, { perms });
    expect(screen.getByRole('button', { name: /Report \+10 min delay/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Update ETA' }));
    fireEvent.change(screen.getByLabelText('Arriving in (min)'), { target: { value: '35' } });
    fireEvent.change(screen.getByLabelText(/Source \/ note/), { target: { value: 'Crew phone update' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save ETA' }));
    await waitFor(() => expect(updateEta).toHaveBeenCalledWith(5, { eta_min: 35, note: 'Crew phone update' }));
    a.unmount();

    const b = renderWithBackend(<TransferActions tr={tr('accepted')} nowMinute={620} />, { perms });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel transfer' }));
    const confirmCancel = screen.getByRole('button', { name: 'Confirm cancel' }) as HTMLButtonElement;
    expect(confirmCancel.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/Reason for cancellation/), { target: { value: 'Redirected to closer hospital' } });
    expect(confirmCancel.disabled).toBe(false);
    fireEvent.click(confirmCancel);
    await waitFor(() => expect(cancel).toHaveBeenCalledWith(5, { reason: 'Redirected to closer hospital' }));
    b.unmount();

    renderWithBackend(<TransferActions tr={tr('arrived')} nowMinute={645} />, { perms });
    expect(screen.queryByRole('button', { name: /Report \+10 min delay/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Update ETA' })).toBeNull();
  });

  it("offers the CT department's case to receiving staff only, never to the referring hospital", () => {
    const perms = ['transfers:write', 'clinical:read'];
    const ui = (
      <CaseProvider>
        <TransferActions tr={tr('accepted')} nowMinute={620} />
      </CaseProvider>
    );
    const r = renderWithBackend(ui, { perms, user: { role: 'transfer_coordinator', hospital: 'HOSP-B', hospital_role: 'receiving' } });
    expect(screen.getByRole('button', { name: 'Open case TR-005' })).toBeTruthy();
    r.unmount();
    renderWithBackend(ui, { perms, user: { role: 'transfer_coordinator', hospital: 'HOSP-A', hospital_role: 'referring' } });
    expect(screen.queryByRole('button', { name: 'Open case TR-005' })).toBeNull();
  });

  it('shows no actions to roles without transfer or clinical permissions', () => {
    const { container } = renderWithBackend(<TransferActions tr={tr('requested')} />, { perms: [] });
    expect(container.querySelectorAll('button')).toHaveLength(0);
  });
});

describe('NewReferralButton', () => {
  it('creates a referral from the coordinator hospital with optional happened-at time', async () => {
    vi.spyOn(api, 'hospitals').mockResolvedValue([
      { code: 'HOSP-B', name: 'Hospital B', role: 'receiving' },
      { code: 'HOSP-A', name: 'Hospital A', role: 'referring' },
      { code: 'HOSP-C', name: 'District Hospital C', role: 'referring' },
    ]);
    const create = vi.spyOn(api, 'createTransfer').mockResolvedValue({ id: 9, code: 'TR-009' });
    const { refresh, toasts } = renderWithBackend(<NewReferralButton />, {
      perms: ['transfers:write'],
      user: { hospital: 'HOSP-A' },
    });
    fireEvent.click(screen.getByRole('button', { name: /New referral/ }));
    await screen.findByRole('option', { name: 'District Hospital C' });
    expect(screen.queryByRole('option', { name: 'Hospital B' })).toBeNull(); // the receiving hospital cannot refer
    expect((screen.getByLabelText('Referring hospital') as HTMLSelectElement).value).toBe('HOSP-A');
    fireEvent.change(screen.getByLabelText('Protocol'), { target: { value: 'cta' } });
    fireEvent.click(screen.getByRole('switch', { name: 'Contrast' }));
    fireEvent.change(screen.getByLabelText('Departs in (min)'), { target: { value: '15' } });
    fireEvent.change(screen.getByLabelText(/Happened at/), { target: { value: '09:50' } });
    fireEvent.change(screen.getByLabelText(/Clinical summary/), { target: { value: 'synthetic stroke work-up' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send referral' }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith(
        expect.objectContaining({
          referring_code: 'HOSP-A',
          protocol: 'cta',
          contrast: true,
          departure_in_min: 15,
          happened_at_minute: 590,
          clinical_summary: 'synthetic stroke work-up',
          urgency: 'urgent',
        }),
        expect.any(String),
      ),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(toasts.at(-1)?.title).toMatch(/TR-009/);
  });

  it('is hidden from roles that cannot manage transfers', () => {
    renderWithBackend(<NewReferralButton />, { perms: [] });
    expect(screen.queryByRole('button', { name: /New referral/ })).toBeNull();
  });
});
