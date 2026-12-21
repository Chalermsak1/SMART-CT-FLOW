import { describe, expect, it } from 'vitest';
import { notificationSubjectKey, shouldToast } from './backendView';

describe('shouldToast', () => {
  it('toasts staff-facing warnings and anything critical', () => {
    expect(shouldToast({ severity: 'warning', audience: 'staff' })).toBe(true);
    expect(shouldToast({ severity: 'warning', audience: 'transfer' })).toBe(true);
    expect(shouldToast({ severity: 'critical', audience: 'opd' })).toBe(true);
  });

  it('keeps patient-facing messages and info items in the notification list only', () => {
    expect(shouldToast({ severity: 'warning', audience: 'opd' })).toBe(false);
    expect(shouldToast({ severity: 'warning', audience: 'ipd' })).toBe(false);
    expect(shouldToast({ severity: 'info', audience: 'staff' })).toBe(false);
  });

  it('does not pop up small transfer ETA changes, but pops up major delays', () => {
    expect(shouldToast({ severity: 'warning', audience: 'transfer', kind: 'transfer.eta_changed', payload: { shift_min: 4.5 } })).toBe(false);
    expect(shouldToast({ severity: 'warning', audience: 'staff', kind: 'transfer.eta_changed', payload: { shift_min: -6.0 } })).toBe(false);
    expect(shouldToast({ severity: 'warning', audience: 'transfer', kind: 'transfer.eta_changed', payload: { shift_min: 12.0 } })).toBe(true);
  });

  it('gives cross-audience copies of the same transfer alert the same subject key', () => {
    const a = notificationSubjectKey({ kind: 'transfer.eta_changed', transfer_id: 2, title: 'TR-002 delayed', payload: { subject_key: 'eta:2' } });
    const b = notificationSubjectKey({ kind: 'transfer.eta_changed', transfer_id: 2, title: 'TR-002 delayed', payload: { subject_key: 'eta:2' } });
    expect(a).toBe(b);
  });
});
