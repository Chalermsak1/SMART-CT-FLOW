import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api } from '../../api/client';
import type { CalibrationReport, DepartmentSettings, MachineInfo } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { CalibrationImportCard, DepartmentSettingsCard, RoomSettingsCard } from './HospitalFitPanel';

const settings: DepartmentSettings = {
  opening_min: 480, closing_min: 1200, opening: '08:00', closing: '20:00', door_to_ct_target_min: 25, ct_within_target_min: 60, row_version: 2,
  defaults: { opening_min: 480, closing_min: 1200, door_to_ct_target_min: 25, ct_within_target_min: 60 },
};
const room = (id: string, v: number): MachineInfo =>
  ({ id, name: `${id} scanner`, lane: 'complex', status: 'available', transport_from_ed_min: 1.5, staff_ready: true, injector_prime_min: 2, max_weight_kg: 200, icu_capable: true, row_version: v }) as MachineInfo;

afterEach(() => vi.restoreAllMocks());

describe('DepartmentSettingsCard', () => {
  it('saves opening hours and targets with the version it read', async () => {
    vi.spyOn(api, 'departmentSettings').mockResolvedValue(settings);
    const save = vi.spyOn(api, 'updateDepartmentSettings').mockResolvedValue({ ...settings, closing_min: 960, closing: '16:00', door_to_ct_target_min: 20, row_version: 3 });
    const { toasts, container } = renderWithBackend(<DepartmentSettingsCard />, { perms: ['department:settings'] });
    const closing = (await screen.findByLabelText('Closes')) as HTMLInputElement;
    expect(closing.value).toBe('20:00');
    fireEvent.change(closing, { target: { value: '16:00' } });
    fireEvent.change(screen.getByLabelText('Door-to-CT target (min)'), { target: { value: '20' } });
    expect(await axeViolations(container)).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Save department settings' }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith({ opening_min: 480, closing_min: 960, door_to_ct_target_min: 20, ct_within_target_min: 60, expected_version: 2 }),
    );
    expect(toasts.at(-1)?.title).toBe('Department settings saved');
  });

  it('refuses closing before opening without calling the server, and shows server refusals', async () => {
    vi.spyOn(api, 'departmentSettings').mockResolvedValue(settings);
    const save = vi.spyOn(api, 'updateDepartmentSettings').mockRejectedValue(new ApiError(409, 'stale', 'settings were changed by someone else'));
    renderWithBackend(<DepartmentSettingsCard />, { perms: ['department:settings'] });
    fireEvent.change(await screen.findByLabelText('Closes'), { target: { value: '07:00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save department settings' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/must be after/);
    expect(save).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Closes'), { target: { value: '18:00' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save department settings' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/changed by someone else/);
  });

  it('is read-only without department:settings', async () => {
    vi.spyOn(api, 'departmentSettings').mockResolvedValue(settings);
    renderWithBackend(<DepartmentSettingsCard />, { perms: [] });
    expect(((await screen.findByLabelText('Opens')) as HTMLInputElement).disabled).toBe(true);
    expect(screen.queryByRole('button', { name: 'Save department settings' })).toBeNull();
    expect(screen.getByText(/radiologist or an administrator/)).toBeTruthy();
  });
});

describe('RoomSettingsCard', () => {
  it('saves a room’s local facts with its row version', async () => {
    vi.spyOn(api, 'machines').mockResolvedValue([room('CT-1', 1), room('CT-2', 4)]);
    const save = vi.spyOn(api, 'updateMachineSettings').mockResolvedValue({ ...room('CT-2', 5), transport_from_ed_min: 6, staff_ready: false });
    const { toasts, container } = renderWithBackend(<RoomSettingsCard />, { perms: ['machines:write'] });
    const ct2 = await screen.findByRole('group', { name: 'CT-2' });
    fireEvent.change(within(ct2).getByLabelText('ED to room (min)'), { target: { value: '6' } });
    fireEvent.click(within(ct2).getByLabelText('CT staff on site'));
    expect(await axeViolations(container)).toEqual([]);
    fireEvent.click(within(ct2).getByRole('button', { name: 'Save CT-2' }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith('CT-2', { transport_from_ed_min: 6, staff_ready: false, injector_prime_min: 2, max_weight_kg: 200, icu_capable: true, expected_row_version: 4 }),
    );
    expect(toasts.at(-1)?.title).toBe('CT-2 settings saved');
  });

  it('is read-only without machines:write', async () => {
    vi.spyOn(api, 'machines').mockResolvedValue([room('CT-1', 1)]);
    renderWithBackend(<RoomSettingsCard />, { perms: [] });
    const ct1 = await screen.findByRole('group', { name: 'CT-1' });
    expect((within(ct1).getByLabelText('ED to room (min)') as HTMLInputElement).disabled).toBe(true);
    expect(within(ct1).queryByRole('button', { name: 'Save CT-1' })).toBeNull();
  });
});

describe('CalibrationImportCard', () => {
  const report: CalibrationReport = {
    rows: { read: 403, used: 400, skipped: { protocol: 1, room_minutes: 2 } },
    ignored_columns: [],
    split: { fit: 280, holdout: 120, first: '2026-10-05', fit_until: '2026-10-28', holdout_from: '2026-10-28', last: '2026-11-06' },
    factors: { abdomen: 1.12, brain: 0.93 },
    spread: { p80: 1.02, p90: 1.05 },
    per_protocol: { abdomen: { n_fit: 84, median_ratio: 1.15, factor: 1.12, n_holdout: 36, holdout_mae_current: 2.4, holdout_mae_imported: 1.6 } },
    holdout: {
      current: { n: 120, mae_min: 1.53, bias_min: 0.4, p80_coverage: 0.79, p90_coverage: 0.908 },
      imported: { n: 120, mae_min: 1.33, bias_min: 0.0, p80_coverage: 0.83, p90_coverage: 0.942 },
    },
    better_on_holdout: true,
    p90_tolerance: 0.055,
    applied: false,
    note: 'Checked on the later 30% of your data.',
  };

  it('checks a synthetic example and applies it with a note', async () => {
    vi.spyOn(api, 'calibrationImport').mockResolvedValue(null);
    vi.spyOn(api, 'calibrationSample').mockResolvedValue('date,protocol,contrast,room_minutes\n...');
    const prev = vi.spyOn(api, 'previewCalibrationImport').mockResolvedValue(report);
    const apply = vi.spyOn(api, 'applyCalibrationImport').mockResolvedValue({ ...report, applied: true, version_id: 7, version: 'import-1' });
    const { toasts, container } = renderWithBackend(<CalibrationImportCard />, { perms: ['analytics:run', 'ai:train'] });
    fireEvent.click(await screen.findByRole('button', { name: 'Use the synthetic example' }));
    await waitFor(() => expect(prev).toHaveBeenCalledWith('date,protocol,contrast,room_minutes\n...'));
    const result = await screen.findByRole('table', { name: 'Check on the later 30% of the data' });
    expect(within(result).getByText('1.53')).toBeTruthy();
    expect(within(result).getByText('1.33')).toBeTruthy();
    expect(screen.getByText(/400 of 403 rows used/)).toBeTruthy();
    expect(screen.getByText(/abdomen ×1.12/)).toBeTruthy();
    expect(await axeViolations(container)).toEqual([]);
    fireEvent.change(screen.getByLabelText('Where the data came from (optional)'), { target: { value: 'synthetic example' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply to predictions' }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith('date,protocol,contrast,room_minutes\n...', 'synthetic example'));
    expect(toasts.at(-1)?.title).toBe('Predictions now start from your data');
  });

  it('shows a refusal (identifier columns) and offers no apply without ai:train', async () => {
    vi.spyOn(api, 'calibrationImport').mockResolvedValue(null);
    vi.spyOn(api, 'previewCalibrationImport').mockRejectedValue(new ApiError(422, 'validation_failed', 'Remove identifying columns before uploading: hn'));
    renderWithBackend(<CalibrationImportCard />, { perms: ['analytics:run'] });
    const file = new File(['date,hn,protocol,contrast,room_minutes\n'], 'export.csv', { type: 'text/csv' });
    fireEvent.change(await screen.findByLabelText('CSV file of past room times'), { target: { files: [file] } });
    expect((await screen.findByRole('alert')).textContent).toMatch(/identifying columns/);
    expect(screen.queryByRole('button', { name: 'Apply to predictions' })).toBeNull();
  });

  it('shows the import in use and lets an analyst stop using it', async () => {
    vi.spyOn(api, 'calibrationImport').mockResolvedValue({ version_id: 7, version: 'import-1', applied_at: '2026-12-16T07:00:00Z', rows: 400, fit: 280, holdout: 120, note: 'RIS export', factors: { abdomen: 1.12 }, date_range: ['2026-10-05', '2026-11-06'], holdout_check: report.holdout });
    const rm = vi.spyOn(api, 'removeCalibrationImport').mockResolvedValue({ removed: true });
    renderWithBackend(<CalibrationImportCard />, { perms: ['analytics:run', 'ai:train'] });
    expect((await screen.findByText(/In use: import-1/)).textContent).toMatch(/400 rows, 2026-10-05 to 2026-11-06 · RIS export/);
    fireEvent.click(screen.getByRole('button', { name: 'Stop using it' }));
    await waitFor(() => expect(rm).toHaveBeenCalled());
  });
});
