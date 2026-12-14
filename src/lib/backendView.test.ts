import { describe, expect, it } from 'vitest';
import { shouldToast } from './backendView';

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
});
