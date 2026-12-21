import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { useToast } from '../../hooks/useToast';
import { ToastProvider } from './Toasts';

function Trigger() {
  const toast = useToast();
  return (
    <div>
      <button type="button" onClick={() => toast.push({ tone: 'warning', title: 'TR-001 delayed', message: 'Arriving 14:20', dedupKey: 'eta:1' })}>
        Push dup
      </button>
      <button type="button" onClick={() => toast.push({ tone: 'info', title: 'Alert A' })}>
        Push A
      </button>
      <button type="button" onClick={() => toast.push({ tone: 'info', title: 'Alert B' })}>
        Push B
      </button>
      <button type="button" onClick={() => toast.push({ tone: 'info', title: 'Alert C' })}>
        Push C
      </button>
      <button type="button" onClick={() => toast.push({ tone: 'warning', title: 'Background alert 1', background: true })}>
        Push BG1
      </button>
      <button type="button" onClick={() => toast.push({ tone: 'warning', title: 'Background alert 2', background: true })}>
        Push BG2
      </button>
    </div>
  );
}

describe('ToastProvider', () => {
  it('merges duplicate notifications in place instead of stacking them', () => {
    render(
      <ToastProvider>
        <Trigger />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText('Push dup'));
    fireEvent.click(screen.getByText('Push dup'));
    expect(screen.getAllByRole('status')).toHaveLength(1);
    expect(screen.getByText('×2')).toBeTruthy();
  });

  it('shows at most two toasts at a time and keeps user confirmations ahead of background alerts', () => {
    render(
      <ToastProvider>
        <Trigger />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByText('Push A'));
    fireEvent.click(screen.getByText('Push BG1'));
    fireEvent.click(screen.getByText('Push BG2'));
    expect(screen.getAllByRole('status')).toHaveLength(2);
    expect(screen.getByText('Alert A')).toBeTruthy();
    expect(screen.getByText('Background alert 2')).toBeTruthy();
    expect(screen.queryByText('Background alert 1')).toBeNull();
  });
});
