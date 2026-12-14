import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { TransferSnapshot } from '../../api/types';
import { renderWithBackend } from '../../test/render';
import { NewReferralButton, TransferActions } from './TransferControls';

const tr = (status: TransferSnapshot['status']): TransferSnapshot =>
  ({ id: 5, code: 'TR-005', status, urgency: 'urgent', exam_id: 50, pseudo_id: 'P-1', protocol: 'cta', contrast: true, referring: { code: 'HOSP-A', name: 'Hospital A' }, receiving: { code: 'HOSP-B', name: 'Hospital B' } }) as TransferSnapshot;

describe('TransferActions', () => {
  it('walks a transfer through accept → patient ready → depart', async () => {
    const accept = vi.spyOn(api, 'acceptTransfer').mockResolvedValue({});
    const ready = vi.spyOn(api, 'transferPatientReady').mockResolvedValue({});
    const depart = vi.spyOn(api, 'departTransfer').mockResolvedValue({});
    const perms = ['transfers:write'];

    const a = renderWithBackend(<TransferActions tr={tr('requested')} />, { perms });
    fireEvent.click(screen.getByRole('button', { name: 'Accept transfer' }));
    await waitFor(() => expect(accept).toHaveBeenCalledWith(5));
    await waitFor(() => expect(a.refresh).toHaveBeenCalled());
    a.unmount();

    const b = renderWithBackend(<TransferActions tr={tr('accepted')} />, { perms });
    fireEvent.click(screen.getByRole('button', { name: 'Patient ready' }));
    await waitFor(() => expect(ready).toHaveBeenCalledWith(5));
    b.unmount();

    renderWithBackend(<TransferActions tr={tr('patient_ready')} />, { perms });
    expect(screen.queryByRole('button', { name: 'Patient ready' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Ambulance departed' }));
    await waitFor(() => expect(depart).toHaveBeenCalledWith(5));
  });

  it('reports a traffic delay only while the ambulance is on the road or about to leave', () => {
    const { unmount } = renderWithBackend(<TransferActions tr={tr('departed')} />, { perms: ['transfers:write'] });
    expect(screen.getByRole('button', { name: /Report \+10 min delay/ })).toBeTruthy();
    unmount();
    renderWithBackend(<TransferActions tr={tr('arrived')} />, { perms: ['transfers:write'] });
    expect(screen.queryByRole('button', { name: /Report \+10 min delay/ })).toBeNull();
  });

  it('shows no actions to roles without transfers:write', () => {
    const { container } = renderWithBackend(<TransferActions tr={tr('requested')} />, { perms: [] });
    expect(container.querySelectorAll('button')).toHaveLength(0);
  });
});

describe('NewReferralButton', () => {
  it('creates a referral from the coordinator hospital with the chosen exam', async () => {
    vi.spyOn(api, 'hospitals').mockResolvedValue([
      { code: 'HOSP-B', name: 'Hospital B', role: 'receiving' },
      { code: 'HOSP-A', name: 'Hospital A', role: 'referring' },
      { code: 'HOSP-C', name: 'District Hospital C', role: 'referring' },
    ]);
    const create = vi.spyOn(api, 'createTransfer').mockResolvedValue({ id: 9, code: 'TR-009' });
    const { refresh, toasts } = renderWithBackend(<NewReferralButton />, { perms: ['transfers:write'], user: { hospital: 'HOSP-A' } });
    fireEvent.click(screen.getByRole('button', { name: /New referral/ }));
    await screen.findByRole('option', { name: 'District Hospital C' });
    expect(screen.queryByRole('option', { name: 'Hospital B' })).toBeNull(); // the receiving hospital cannot refer
    expect((screen.getByLabelText('Referring hospital') as HTMLSelectElement).value).toBe('HOSP-A');
    fireEvent.change(screen.getByLabelText('Protocol'), { target: { value: 'cta' } });
    fireEvent.click(screen.getByRole('switch', { name: 'Contrast' }));
    fireEvent.change(screen.getByLabelText('Departs in (min)'), { target: { value: '15' } });
    fireEvent.change(screen.getByLabelText(/Clinical summary/), { target: { value: 'synthetic stroke work-up' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send referral' }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith(
        expect.objectContaining({ referring_code: 'HOSP-A', protocol: 'cta', contrast: true, departure_in_min: 15, clinical_summary: 'synthetic stroke work-up', urgency: 'urgent' }),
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
