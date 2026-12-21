import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { AuthUser, WhatIfResponse } from '../../api/types';
import { makeSnapshot, pendingPlan, sampleTransfer } from '../../test/fixtures';
import { renderWithBackend } from '../../test/render';
import { Header } from '../layout/Header';
import { Button } from '../layout/primitives';
import { BackendEmergencyModal } from './BackendEmergencyModal';
import { BackendLive } from './BackendLive';
import { ApprovalsPanel, BackendPrepPanel, BackendTransferPanel } from './BackendPanels';

describe('Clinical usability and safety fixes (items 1–9)', () => {
  it('item 1: puts Needs you now at the top with decision count for radiologist and prep bay for nurse', () => {
    vi.spyOn(api, 'scenarios').mockResolvedValue({});
    const snap = makeSnapshot();
    const a = renderWithBackend(<BackendLive />, {
      perms: ['operations:read', 'scheduler:approve'],
      user: { role: 'radiologist', hospital: 'HOSP-B', hospital_role: 'receiving' },
      backend: { snapshot: snap },
    });
    const strip = screen.getByLabelText('Needs you now');
    expect(within(strip).getByText('1 decision waiting for you')).toBeTruthy();
    expect(within(strip).getByText('Schedule Approvals')).toBeTruthy();
    expect(screen.getAllByText('Schedule Approvals')).toHaveLength(1);
    a.unmount();

    renderWithBackend(<BackendLive />, {
      perms: ['operations:read', 'prep:update'],
      user: { role: 'nurse', hospital: 'HOSP-B', hospital_role: 'receiving' },
      backend: { snapshot: snap },
    });
    const nurseStrip = screen.getByLabelText('Needs you now');
    expect(within(nurseStrip).getByText('Pre-Scan Prep Bay')).toBeTruthy();
    expect(screen.getAllByText('Pre-Scan Prep Bay')).toHaveLength(1);
  });

  it('item 2: At the ED door emergency form defaults readiness checks to Not known and sends null', async () => {
    const whatIf = vi.spyOn(api, 'emergencyWhatIf').mockResolvedValue({
      dry_run: true,
      now: 620,
      case_type: 'both_idle',
      recommended_machine: 'CT-1',
      recommended_door_to_ct_min: 11.5,
      rationale: ['both rooms are free; transport, setup and readiness decide'],
      options: [
        {
          machine_id: 'CT-1',
          compatible: true,
          door_to_ct_min: 11.5,
          analysis: {
            machine_id: 'CT-1',
            compatible: true,
            reason: null,
            busy: false,
            active_label: null,
            active_phase: null,
            remaining_scan_min: 0,
            remaining_total_p50: 0,
            remaining_total_p90: 0,
            available_at: 620,
            available_p90: 620,
            changeover_min: 0,
            in_room_setup_min: 2,
            transport_min: 1,
            staff_ready: true,
            preferred_lane: true,
            uncertainty_min: 0,
            room_in_at: 629,
            scan_start_p50: 631,
            door_to_ct_p50: 11.5,
            door_to_ct_p90: 14.0,
            readiness_penalty: 2.5,
          },
          changes: { affected_count: 0, delayed_count: 0, earlier_count: 0, moved_count: 0, avg_delay_min: 0, max_delay_min: 0, total_delay_patient_min: 0 },
          solver: { status: 'OPTIMAL', solve_ms: 3.7, window: 1 },
        },
      ],
      best_door_to_ct_min: 11.5,
      note: 'Preview only',
    } as WhatIfResponse);

    renderWithBackend(<BackendEmergencyModal open onClose={() => undefined} />, {
      perms: ['emergency:create'],
      backend: { snapshot: makeSnapshot() },
    });
    for (const groupName of ['IV line in place', 'Contrast safety screen', 'Kidney function (eGFR)']) {
      const grp = screen.getByRole('radiogroup', { name: groupName });
      expect(within(grp).getByRole('radio', { name: 'Not known' }).getAttribute('aria-checked')).toBe('true');
      expect(within(grp).getByRole('radio', { name: 'Yes' }).getAttribute('aria-checked')).toBe('false');
    }
    await waitFor(() =>
      expect(whatIf).toHaveBeenCalledWith(
        'stroke',
        expect.objectContaining({ iv_in_situ: null, contrast_screened: null, egfr_available: null }),
      ),
    );
    // Item 7: plain language heading and technical solver detail tucked inside Details.
    expect(screen.getByText(/Routing preview on the live queue — nothing is saved yet/)).toBeTruthy();
    expect(screen.queryByText(/CP-SAT what-if/)).toBeNull();
    expect(screen.getByText('Details')).toBeTruthy();
  });

  it('item 3: schedule approval row shows avg/max delay and disables Approve until Review is opened', async () => {
    vi.spyOn(api, 'plan').mockResolvedValue({
      id: 12,
      version: 5,
      kind: 'transfer',
      status: 'proposed',
      reason: pendingPlan.reason,
      service_day: '2026-12-17',
      based_on_version: 4,
      parent_plan_id: 10,
      rollback_of_plan_id: null,
      emergency_case_id: null,
      created_at: '',
      sim_at: '',
      decided_at: null,
      content_hash: 'abc',
      solver: {},
      metrics: {},
      assignments: [],
      changes: {
        affected_count: 41,
        delayed_count: 14,
        earlier_count: 2,
        moved_count: 2,
        avg_delay_min: 4.2,
        max_delay_min: 11.5,
        total_delay_patient_min: 58.8,
        affected: [{ exam_id: 1, label: 'PX-0001', priority: 3, from_machine: 'CT-1', to_machine: 'CT-1', old_start: '14:00', new_start: '14:11', shift_min: 11.5, moved_machine: false }],
      },
    });
    renderWithBackend(<ApprovalsPanel snap={makeSnapshot()} />, { perms: ['scheduler:approve'] });
    expect(screen.getByText(/41 patients re-timed/)).toBeTruthy();
    expect(screen.getByText(/avg \+4\.2 min, max \+11\.5 min delay/)).toBeTruthy();
    const approveBtn = screen.getByRole('button', { name: 'Approve' }) as HTMLButtonElement;
    expect(approveBtn.disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Review' }));
    await screen.findByText('PX-0001');
    expect(approveBtn.disabled).toBe(false);
  });

  it('item 4: referring hospital coordinator sees only own referrals and no Hospital B CT queue', () => {
    vi.spyOn(api, 'scenarios').mockResolvedValue({});
    const snap = makeSnapshot({ scope: 'referring', machines: [], queue: {}, prep: { bays: [], upcoming: [] }, emergencies: [], schedule: { active_version: 4, active_plan_id: null, pending: [] } });
    renderWithBackend(<BackendLive />, {
      perms: ['operations:read', 'transfers:write'],
      user: { role: 'transfer_coordinator', hospital: 'HOSP-A', hospital_role: 'referring' } as Partial<AuthUser>,
      backend: { snapshot: snap },
    });
    expect(screen.getByText("Your Hospital's Referrals")).toBeTruthy();
    expect(screen.getByText('TR-002')).toBeTruthy();
    expect(screen.queryByText('Queue · approved schedule')).toBeNull();
    expect(screen.queryByText('Register emergency')).toBeNull();
    expect(screen.queryByText('Daily Progress')).toBeNull();
  });

  it('item 5 & 6: Header collapses tabs behind a mobile switcher and filled buttons use a dark focus outline', () => {
    renderWithBackend(<Header tab="live" onTab={() => undefined} liveTime={620} liveRunning={false} speedLabel="60×" />);
    const switcher = screen.getByRole('button', { name: /Switch view/ });
    expect(switcher.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(switcher);
    expect(switcher.getAttribute('aria-expanded')).toBe('true');

    const { container } = renderWithBackend(
      <div>
        <Button variant="danger">Register emergency</Button>
        <Button variant="primary">Resume</Button>
      </div>,
    );
    for (const btn of container.querySelectorAll('button')) {
      expect(btn.className).toContain('focus-visible:outline-ink');
    }
  });

  it('item 7 & 9: Prep bay labels IV, eGFR and Metal check explicitly; FHIR ID sits inside Details', () => {
    const snap = makeSnapshot();
    renderWithBackend(
      <div>
        <BackendPrepPanel snap={snap} t={620} />
        <BackendTransferPanel snap={snap} t={620} />
      </div>,
      { perms: ['operations:read'] },
    );
    expect(screen.getByText('IV: done')).toBeTruthy();
    expect(screen.getByText('eGFR: pending')).toBeTruthy();
    expect(screen.getByText('Metal check: pending')).toBeTruthy();
    const details = screen.getByText('Details').closest('details');
    expect(details).toBeTruthy();
    expect(details?.open).toBe(false);
    expect(details?.textContent).toContain('ServiceRequest/sr-tr-002');
  });

  it('Referral P0: shows named accepting physician and separate Happened vs Recorded timestamps on transfer card', () => {
    const snap = makeSnapshot({
      transfers: [
        {
          ...sampleTransfer,
          priority: 3,
          accepting_physician: 'Dr. Somchai (Neurology)',
          acceptance_channel: 'phone',
          timestamps: {
            requested: { happened: 595, happened_at: '2026-12-17T09:55:00+07:00', recorded: 605, recorded_at: '2026-12-17T10:05:00+07:00', lag_min: 10 },
            accepted: { happened: 602, happened_at: '2026-12-17T10:02:00+07:00', recorded: 605, recorded_at: '2026-12-17T10:05:00+07:00', lag_min: 3 },
          },
        },
      ],
    });
    renderWithBackend(<BackendTransferPanel snap={snap} t={620} />, { perms: ['operations:read'] });
    expect(screen.getByText('Dr. Somchai (Neurology)')).toBeTruthy();
    const milestones = screen.getByLabelText('Milestone timestamps');
    expect(within(milestones).getByText('09:55')).toBeTruthy();
    expect(within(milestones).getByText('(+10m)')).toBeTruthy();
    expect(within(milestones).getByText('10:02')).toBeTruthy();
  });
});
