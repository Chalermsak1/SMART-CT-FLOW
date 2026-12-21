import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { ReplyPreview } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { PasteReplyDialog, SendMessageDialog } from './ReferralMessageDialogs';

const tr = { id: 7, code: 'TR-007' };
const MESSAGE = '[Hospital B · CT] รับผู้ป่วยแล้ว  TR-007 · CTA หลอดเลือด\n…\nTR-007\nออกจาก รพ. เวลา: __:__';
const preview: ReplyPreview = {
  code: 'TR-007', departed: '14:10',
  fields: { prev_contrast_reaction: 'no', kidney_risk: 'unknown', egfr: { value: 58, test_date: '15 ธ.ค.' }, iv_line: null, weight: { kg: 72 }, outside_imaging: { text: 'มี เวลา 13:10 (CD)' } },
};

afterEach(() => vi.restoreAllMocks());

describe('SendMessageDialog', () => {
  it('shows the server message read-only, falls back to selecting it when copy fails, and records the send', async () => {
    vi.spyOn(api, 'referralMessage').mockResolvedValue({ message: MESSAGE, template: 'TR-007', code: 'TR-007' });
    const sent = vi.spyOn(api, 'markMessageSent').mockResolvedValue({});
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) }, configurable: true });
    const onClose = vi.fn();
    const { toasts, container } = renderWithBackend(<SendMessageDialog tr={tr} open onClose={onClose} />, { perms: ['transfers:write'] });
    const box = (await screen.findByLabelText('Message')) as HTMLTextAreaElement;
    await waitFor(() => expect(box.value).toBe(MESSAGE));
    expect(box.readOnly).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    expect((await screen.findByRole('status')).textContent).toMatch(/press Ctrl\+C/);
    expect([box.selectionStart, box.selectionEnd]).toEqual([0, MESSAGE.length]);
    expect(await axeViolations(container)).toEqual([]);
    fireEvent.change(screen.getByLabelText('Sent by'), { target: { value: 'line' } });
    fireEvent.click(screen.getByRole('button', { name: 'Mark as sent' }));
    await waitFor(() => expect(sent).toHaveBeenCalledWith(7, 'line'));
    expect(toasts.at(-1)?.title).toBe('Message for TR-007 recorded as sent');
    expect(onClose).toHaveBeenCalled();
  });
});

describe('PasteReplyDialog', () => {
  it('reads the reply, ticks only what was read, and saves only the ticked items', async () => {
    const read = vi.spyOn(api, 'previewReply').mockResolvedValue(preview);
    const save = vi.spyOn(api, 'saveReply').mockResolvedValue({ saved: ['prev_contrast_reaction', 'kidney_risk', 'weight', 'outside_imaging'], departed: '14:10' });
    const onClose = vi.fn();
    const { toasts } = renderWithBackend(<PasteReplyDialog tr={tr} open onClose={onClose} />, { perms: ['transfers:write'] });
    fireEvent.change(screen.getByLabelText('Reply text'), { target: { value: 'TR-007\n…' } });
    fireEvent.click(screen.getByRole('button', { name: 'Read reply' }));
    await waitFor(() => expect(read).toHaveBeenCalledWith(7, 'TR-007\n…'));
    const table = await screen.findByRole('table');
    const weight = within(table).getByRole('checkbox', { name: /Use Weight/ }) as HTMLInputElement;
    expect(weight.checked).toBe(true);
    expect(within(table).getByText('72 kg')).toBeTruthy();
    const iv = within(table).getByRole('checkbox', { name: /Use IV line/ }) as HTMLInputElement;
    expect([iv.checked, iv.disabled]).toEqual([false, true]);
    expect(within(table).getByText(/Not read/)).toBeTruthy();
    expect((within(table).getByRole('checkbox', { name: /Use Left the referring hospital/ }) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(within(table).getByRole('checkbox', { name: /Use eGFR/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm and save' }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(7, 'TR-007\n…', ['prev_contrast_reaction', 'kidney_risk', 'weight', 'outside_imaging'], true));
    expect(toasts.at(-1)?.title).toBe('Reply for TR-007 saved (4 items)');
    expect(onClose).toHaveBeenCalled();
  });

  it('leaves an item already checked against the original unticked and locked, so the rest can still be saved', async () => {
    vi.spyOn(api, 'previewReply').mockResolvedValue({ ...preview, already_checked: ['weight'] });
    const save = vi.spyOn(api, 'saveReply').mockResolvedValue({ saved: ['prev_contrast_reaction', 'kidney_risk', 'egfr', 'outside_imaging'], departed: '14:10' });
    renderWithBackend(<PasteReplyDialog tr={tr} open onClose={vi.fn()} />, { perms: ['transfers:write'] });
    fireEvent.change(screen.getByLabelText('Reply text'), { target: { value: 'TR-007\n…' } });
    fireEvent.click(screen.getByRole('button', { name: 'Read reply' }));
    const table = await screen.findByRole('table');
    const weight = within(table).getByRole('checkbox', { name: /Use Weight/ }) as HTMLInputElement;
    expect([weight.checked, weight.disabled]).toEqual([false, true]);
    expect(within(table).getByText(/Already checked against the original/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm and save' }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(7, 'TR-007\n…', ['prev_contrast_reaction', 'kidney_risk', 'egfr', 'outside_imaging'], true));
  });

  it('shows a wrong-patient refusal and saves nothing', async () => {
    vi.spyOn(api, 'previewReply').mockRejectedValue(new ApiError(409, 'conflict', 'this reply is for TR-008, not TR-007; check you picked the right patient. Nothing was saved'));
    const save = vi.spyOn(api, 'saveReply');
    renderWithBackend(<PasteReplyDialog tr={tr} open onClose={vi.fn()} />, { perms: ['transfers:write'] });
    fireEvent.change(screen.getByLabelText('Reply text'), { target: { value: 'TR-008\n…' } });
    fireEvent.click(screen.getByRole('button', { name: 'Read reply' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/for TR-008, not TR-007/);
    expect(screen.queryByRole('button', { name: 'Confirm and save' })).toBeNull();
    expect(save).not.toHaveBeenCalled();
  });
});
