import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { DepartmentSettings, Pathway, ReadinessRule } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { DepartmentRulesPanel } from './DepartmentRulesPanel';

const defaults: Record<Pathway, ReadinessRule> = {
  stroke: { await_egfr: false, hold_until: 'reported' },
  trauma: { await_egfr: false, hold_until: 'reported' },
  pulmonary_embolism: { await_egfr: true, hold_until: 'reported' },
  acute_abdomen: { await_egfr: true, hold_until: 'reported' },
  referral_urgent: { await_egfr: true, hold_until: 'reported' },
  referral_semi_urgent: { await_egfr: true, hold_until: 'reported' },
};
const settings: DepartmentSettings = {
  opening_min: 480, closing_min: 1200, opening: '08:00', closing: '20:00', door_to_ct_target_min: 25, ct_within_target_min: 60, row_version: 2,
  defaults: { opening_min: 480, closing_min: 1200, door_to_ct_target_min: 25, ct_within_target_min: 60 },
  idle_signout_min: 15, readiness_rules: defaults, readiness_rule_defaults: defaults, readiness_rules_confirmed: false, iv_request_text: null,
};

afterEach(() => vi.restoreAllMocks());

describe('DepartmentRulesPanel', () => {
  it('says the defaults are examples until the department saves its own', async () => {
    vi.spyOn(api, 'departmentSettings').mockResolvedValue(settings);
    const { container } = renderWithBackend(<DepartmentRulesPanel />, { perms: ['department:settings'] });
    expect(await screen.findByText('Example defaults — your department must confirm these')).toBeTruthy();
    const stroke = screen.getByRole('group', { name: 'Stroke' });
    expect(within(stroke).getByRole('radio', { name: 'Does not wait' }).getAttribute('aria-checked')).toBe('true');
    expect(await axeViolations(container)).toEqual([]);
  });

  it('saves only what changed, with the version it read, and the IV request and idle time', async () => {
    vi.spyOn(api, 'departmentSettings').mockResolvedValue(settings);
    const save = vi.spyOn(api, 'updateDepartmentSettings').mockResolvedValue({
      ...settings, row_version: 3, readiness_rules_confirmed: true,
      readiness_rules: { ...defaults, pulmonary_embolism: { await_egfr: false, hold_until: 'checked' } }, iv_request_text: '18G right arm', idle_signout_min: 10,
    });
    const { toasts } = renderWithBackend(<DepartmentRulesPanel />, { perms: ['department:settings'] });
    const pe = await screen.findByRole('group', { name: 'Pulmonary embolism' });
    fireEvent.click(within(pe).getByRole('radio', { name: 'Does not wait' }));
    fireEvent.click(within(pe).getByRole('radio', { name: 'checked against the original' }));
    fireEvent.change(screen.getByLabelText(/IV to ask the referring hospital for/), { target: { value: '18G right arm' } });
    fireEvent.change(screen.getByLabelText(/Sign out shared computers after/), { target: { value: '10' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save department rules' }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith({
        readiness_rules: { pulmonary_embolism: { await_egfr: false, hold_until: 'checked' } },
        iv_request_text: '18G right arm', idle_signout_min: 10, expected_version: 2,
      }),
    );
    expect(toasts.at(-1)?.title).toBe('Department rules saved — they apply to patients registered from now on');
    expect(await screen.findByText(/Saved by the department/)).toBeTruthy();
  });

  it('refuses an idle time outside 5–120 without calling the server, and shows server refusals', async () => {
    vi.spyOn(api, 'departmentSettings').mockResolvedValue(settings);
    const save = vi.spyOn(api, 'updateDepartmentSettings').mockRejectedValue(new ApiError(409, 'stale', 'settings changed meanwhile (version 3); reload and apply again'));
    renderWithBackend(<DepartmentRulesPanel />, { perms: ['department:settings'] });
    fireEvent.change(await screen.findByLabelText(/Sign out shared computers after/), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save department rules' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/5 to 120/);
    expect(save).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/Sign out shared computers after/), { target: { value: '20' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save department rules' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/changed meanwhile/);
  });

  it('saves the time an emergency routing may wait for approval, and refuses one outside 1–30', async () => {
    vi.spyOn(api, 'departmentSettings').mockResolvedValue({ ...settings, readiness_rules_confirmed: true, approval_escalate_min: 3 });
    const save = vi.spyOn(api, 'updateDepartmentSettings').mockResolvedValue({ ...settings, readiness_rules_confirmed: true, approval_escalate_min: 5 });
    renderWithBackend(<DepartmentRulesPanel />, { perms: ['department:settings'] });
    const field = await screen.findByLabelText(/Repeat the alert when an emergency routing waits for approval/);
    expect((field as HTMLInputElement).value).toBe('3');
    fireEvent.change(field, { target: { value: '45' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save department rules' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/1 to 30/);
    expect(save).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: '5' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save department rules' }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ approval_escalate_min: 5, expected_version: 2 }));
  });

  it('is not shown without department:settings', () => {
    const spy = vi.spyOn(api, 'departmentSettings').mockResolvedValue(settings);
    const { container } = renderWithBackend(<DepartmentRulesPanel />, { perms: ['clinical:read'] });
    expect(container.textContent).toBe('');
    expect(spy).not.toHaveBeenCalled();
  });
});
