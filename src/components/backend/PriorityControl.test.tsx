import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import { renderWithBackend } from '../../test/render';
import { PriorityControl } from './PriorityControl';

describe('PriorityControl', () => {
  it("starts its accessible name with the visible priority, outside brackets (WCAG 2.5.3 label in name)", () => {
    renderWithBackend(<PriorityControl examId={42} pseudoId="P-7731" priority={3} />, { perms: ['exams:priority'] });
    const chip = screen.getByRole('button', { name: /Set priority for P-7731/ });
    const name = chip.getAttribute('aria-label') ?? '';
    expect(name.startsWith(chip.textContent ?? '')).toBe(true);
    expect(name.replace(/\([^()]*\)/g, '')).toContain('Routine');
  });

  it('lets a radiologist change clinical priority with an audited reason', async () => {
    const set = vi.spyOn(api, 'setExamPriority').mockResolvedValue({});
    const { refresh, toasts } = renderWithBackend(<PriorityControl examId={42} pseudoId="P-7731" priority={3} />, { perms: ['exams:priority'] });
    fireEvent.click(screen.getByRole('button', { name: /Set priority for P-7731/ }));
    const save = screen.getByRole('button', { name: 'Save priority' });
    fireEvent.change(screen.getByLabelText('Priority'), { target: { value: '2' } });
    expect((save as HTMLButtonElement).disabled).toBe(true); // reason still missing
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'suspected PE on bedside echo' } });
    fireEvent.click(save);
    await waitFor(() => expect(set).toHaveBeenCalledWith(42, 2, 'suspected PE on bedside echo'));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(toasts.at(-1)?.title).toBe('P-7731 priority Routine → Urgent');
    expect(toasts.at(-1)?.message).toMatch(/next approved re-plan/);
  });

  it('does not save when the priority is unchanged', () => {
    renderWithBackend(<PriorityControl examId={42} pseudoId="P-7731" priority={3} />, { perms: ['exams:priority'] });
    fireEvent.click(screen.getByRole('button', { name: /Set priority for P-7731/ }));
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'no change' } });
    expect((screen.getByRole('button', { name: 'Save priority' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows the safety refusal from the server', async () => {
    vi.spyOn(api, 'setExamPriority').mockRejectedValue(new ApiError(409, 'safety_violation', 'priority cannot change once the patient is in the room', {}));
    renderWithBackend(<PriorityControl examId={42} pseudoId="P-7731" priority={3} />, { perms: ['exams:priority'] });
    fireEvent.click(screen.getByRole('button', { name: /Set priority for P-7731/ }));
    fireEvent.change(screen.getByLabelText('Priority'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'deteriorating' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save priority' }));
    expect(await screen.findByText(/once the patient is in the room/)).toBeTruthy();
  });

  it('is read-only for roles that cannot set priority', () => {
    renderWithBackend(<PriorityControl examId={42} pseudoId="P-7731" priority={2} />, { perms: [] });
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.getByText('Urgent')).toBeTruthy();
  });
});
