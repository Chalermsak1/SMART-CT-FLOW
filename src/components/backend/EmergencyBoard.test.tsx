import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { EmergencySnapshot, EmergencyTargets, ReadinessItem, Snapshot } from '../../api/types';
import { renderWithBackend } from '../../test/render';
import { EmergencyBoard } from './EmergencyBoard';

const item = (kind: ReadinessItem['kind'], state: ReadinessItem['state'], extra: Partial<ReadinessItem> = {}): ReadinessItem => ({
  kind,
  label: { screening: 'Contrast safety screen', lab_egfr: 'Kidney function (eGFR)', iv_cannulation: 'IV line', team_briefed: 'CT team briefed' }[kind],
  state,
  note: null,
  est_min: state === 'pending' ? 6 : null,
  can_waive: kind === 'lab_egfr' && state === 'pending',
  ...extra,
});

const prealert: EmergencySnapshot = {
  id: 7,
  code: 'ER-007',
  type: 'pulmonary_embolism',
  status: 'approved',
  door: 615,
  case_type: 'case1',
  recommended_machine: 'CT-2',
  machine_id: null,
  proposed_plan_id: 3,
  approved_plan_id: 3,
  predicted_door_to_ct: 31.5,
  actual_door_to_ct: null,
  exam_id: 70,
  pseudo_id: 'PX-AAAA',
  protocol: 'cta',
  exam_status: 'scheduled',
  source: 'ems',
  prealert: true,
  arrived: null,
  eta_in_min: 15,
  contrast: true,
  ed_readiness_min: 22,
  at_risk: true,
  readiness: [item('screening', 'ready'), item('lab_egfr', 'pending', { est_min: 16 }), item('iv_cannulation', 'pending'), item('team_briefed', 'done')],
};

const targets: EmergencyTargets = {
  door_to_ct_target_min: 25,
  ct_within_target_min: 60,
  total: 3,
  scanned: 2,
  door_to_ct_met: 1,
  ct_within_met: 2,
  median_door_to_ct_min: 21.4,
  prealerted: 1,
  stood_down: 0,
  at_risk: [{ code: 'ER-007', predicted_door_to_ct: 31.5 }],
};

const snap = (emergencies: EmergencySnapshot[] = [prealert]) => ({ emergencies, kpis: { targets } }) as unknown as Snapshot;

describe('EmergencyBoard', () => {
  it('shows the pre-alert ETA, the readiness checklist and today against the department targets', () => {
    renderWithBackend(<EmergencyBoard snap={snap()} t={600} />, { perms: ['emergency:create'] });
    const strip = screen.getByLabelText('Emergency targets today');
    expect(within(strip).getByText('1 / 2 met')).toBeTruthy(); // door-to-CT ≤ 25
    expect(within(strip).getByText('2 / 2 met')).toBeTruthy(); // CT within 60
    expect(within(strip).getByText('ER-007 ~32 min')).toBeTruthy();
    expect(screen.getByText('Pre-alert · ambulance')).toBeTruthy();
    expect(screen.getByText('room held')).toBeTruthy();
    expect(screen.getByText(/in 15 min/).textContent).toMatch(/ETA 10:15 · in 15 min · CT-2/);
    expect(screen.getByText(/22 min of ED readiness work left/)).toBeTruthy();
    expect(screen.getByText('Pending · ~16 min')).toBeTruthy();
  });

  it('lets ED staff report an item done but leaves waiving the eGFR wait to a radiologist', async () => {
    const report = vi.spyOn(api, 'emergencyReadiness').mockResolvedValue({} as never);
    const a = renderWithBackend(<EmergencyBoard snap={snap()} t={600} />, { perms: ['emergency:create'] });
    expect(screen.queryByRole('button', { name: /Waive/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Report IV line done' }));
    await waitFor(() => expect(report).toHaveBeenCalledWith(7, 'iv_cannulation', 'done'));
    await waitFor(() => expect(a.refresh).toHaveBeenCalled());
    a.unmount();

    renderWithBackend(<EmergencyBoard snap={snap()} t={600} />, { perms: ['exams:priority'] });
    fireEvent.click(screen.getByRole('button', { name: 'Waive Kidney function (eGFR)' }));
    const confirm = screen.getByRole('button', { name: 'Waive' });
    expect((confirm as HTMLButtonElement).disabled).toBe(true); // a reason is required
    fireEvent.change(screen.getByLabelText(/Reason for waiving/), { target: { value: 'Unstable patient' } });
    fireEvent.click(confirm);
    await waitFor(() => expect(report).toHaveBeenCalledWith(7, 'lab_egfr', 'waive', 'Unstable patient'));
  });

  it('records the arrival, moves the ETA and stands a pre-alert down with a reason', async () => {
    const arrived = vi.spyOn(api, 'emergencyArrived').mockResolvedValue({} as never);
    const eta = vi.spyOn(api, 'emergencyEta').mockResolvedValue({} as never);
    const down = vi.spyOn(api, 'emergencyStandDown').mockResolvedValue({} as never);
    renderWithBackend(<EmergencyBoard snap={snap()} t={600} />, { perms: ['emergency:create'] });
    fireEvent.click(screen.getByRole('button', { name: 'Arrived' }));
    await waitFor(() => expect(arrived).toHaveBeenCalledWith(7));
    fireEvent.click(screen.getByRole('button', { name: 'ETA +5 min' }));
    await waitFor(() => expect(eta).toHaveBeenCalledWith(7, 20));
    fireEvent.click(screen.getByRole('button', { name: 'Stand down' }));
    fireEvent.change(screen.getByLabelText(/Reason for standing down/), { target: { value: 'Diverted' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'Stand down' }).at(-1)!);
    await waitFor(() => expect(down).toHaveBeenCalledWith(7, 'Diverted'));
  });

  it('shows no actions to read-only roles and lists finished cases against the target', () => {
    const done: EmergencySnapshot = { ...prealert, id: 8, code: 'ER-008', status: 'completed', actual_door_to_ct: 18.2, arrived: 612, at_risk: false };
    const { container } = renderWithBackend(<EmergencyBoard snap={snap([prealert, done])} t={600} />, { perms: [] });
    expect(container.querySelectorAll('button')).toHaveLength(0);
    expect(screen.getByText(/door-to-CT 18.2 min · on target/)).toBeTruthy();
  });

  it('shows how long a routing has waited for approval and, past the department time, asks for a second approver', () => {
    const waiting: EmergencySnapshot = { ...prealert, status: 'proposed', approved_plan_id: null, awaiting_since: 600, approval_escalate_min: 3 };
    const { rerender } = renderWithBackend(<EmergencyBoard snap={snap([waiting])} t={601.5} />, { perms: ['emergency:create'] });
    const timer = screen.getByText(/Waiting for approval/);
    expect(timer.textContent).toBe('Waiting for approval 1:30 · the alert repeats at 3 min');
    expect(screen.queryByText(/chief radiographer on duty/)).toBeNull();
    rerender(<EmergencyBoard snap={snap([waiting])} t={603.5} />);
    expect(screen.getByText(/Waiting for approval/).textContent).toBe('Waiting for approval 3:30 · over the department limit of 3 min');
    expect(screen.getByText('Any radiologist or chief radiographer on duty can approve or reject it now.')).toBeTruthy();
  });

  it('shows no approval timer once the routing is decided', () => {
    renderWithBackend(<EmergencyBoard snap={snap([{ ...prealert, awaiting_since: null, approval_escalate_min: 3 }])} t={610} />, { perms: ['emergency:create'] });
    expect(screen.queryByText(/Waiting for approval/)).toBeNull();
  });
});
