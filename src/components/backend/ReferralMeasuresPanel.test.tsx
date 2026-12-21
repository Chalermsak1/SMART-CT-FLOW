import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { ReferralMeasures } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { ReferralMeasuresPanel } from './ReferralMeasuresPanel';

const m: ReferralMeasures = {
  service_day: '2026-12-20',
  acceptance_to_arrival: { n: 12, median_min: 34.4, p90_min: 51 },
  notice_before_arrival: { transfers: { n: 12, median_min: 41, p90_min: 60 }, prealerts: { n: 3, median_min: 12, p90_min: 15 } },
  door_to_ct: { emergencies: { n: 0, median_min: null, p90_min: null }, transfers: { n: 6, median_min: 22, p90_min: 40 } },
  missing_on_arrival: { arrived: 10, by_key: { prev_contrast_reaction: 2, kidney_risk: 3, egfr: 4, iv_line: 1, weight: 5, outside_imaging: 0 } },
  reported_then_differed: 2,
  outside_imaging: { use: 3, repeat: 1, repeat_reasons: ['images not readable'] },
  overrides: { plans_rejected: 1, emergency_forced_room: 0 },
};

afterEach(() => vi.restoreAllMocks());

describe('ReferralMeasuresPanel', () => {
  it('says each measure in a sentence with its n, and holds back values when n is below 5', async () => {
    vi.spyOn(api, 'referralMeasures').mockResolvedValue(m);
    const { container } = renderWithBackend(<ReferralMeasuresPanel />, { perms: ['analytics:run'] });
    expect(await screen.findByText('Acceptance to arrival: median 34 min (n = 12)')).toBeTruthy();
    expect(screen.getByText('Notice before arrival (pre-alerts): not enough cases yet (n = 3)')).toBeTruthy();
    expect(screen.getByText('Door to CT (emergencies): not enough cases yet (n = 0)')).toBeTruthy();
    expect(screen.getByText('Weight: 5')).toBeTruthy();
    expect(screen.getByText('Reported, then differed from the original: 2')).toBeTruthy();
    expect(screen.getByText('Imaging done elsewhere: used 3 · repeated 1')).toBeTruthy();
    expect(await axeViolations(container)).toEqual([]);
  });

  it('is not shown without analytics:run', () => {
    const spy = vi.spyOn(api, 'referralMeasures').mockResolvedValue(m);
    const { container } = renderWithBackend(<ReferralMeasuresPanel />, { perms: ['clinical:read'] });
    expect(container.textContent).toBe('');
    expect(spy).not.toHaveBeenCalled();
  });
});
