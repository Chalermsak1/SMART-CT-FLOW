import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { EmergencySnapshot, ExamBrief, QueueItem, Snapshot, TransferSnapshot } from '../../api/types';
import { DowntimeSheet } from './DowntimeSheet';

const exam = (id: number, pseudo: string, over: Partial<ExamBrief> = {}): ExamBrief => ({
  exam_id: id,
  accession: `EX${id}`,
  pseudo_id: pseudo,
  category: 'OPD',
  protocol: 'chest',
  protocol_label: 'CT Chest',
  contrast: true,
  mobility: 'ambulatory',
  isolation: false,
  priority: 3,
  is_emergency: false,
  status: 'scheduled',
  machine_id: 'CT-1',
  preferred_lane: 'fast_track',
  arrived: null,
  ready: null,
  room_in: null,
  scan_start: null,
  scan_end: null,
  room_out: null,
  expected_arrival: 860,
  appointment: 870,
  est_p50: 10,
  est_p80: 12,
  est_p90: 14,
  rerouted: false,
  tasks: [],
  ...over,
});

const q = (pos: number, e: ExamBrief, planned: number): QueueItem => ({
  ...e,
  position: pos,
  queue_status: 'waiting',
  lane_assist: false,
  planned_start: planned,
  projected_start: planned + 2,
  projected_end: planned + 12,
  wait_so_far: null,
  plan_id: 3,
});

const transfer = (over: Partial<TransferSnapshot>): TransferSnapshot => ({
  id: 5,
  code: 'TR-005',
  status: 'departed',
  urgency: 'urgent',
  exam_id: 77,
  pseudo_id: 'PX-TR05',
  protocol: 'cta',
  contrast: true,
  referring: { id: 4, code: 'HOSP-D', name: 'Hospital D', x: 0, y: 0 },
  receiving: { id: 2, code: 'HOSP-B', name: 'Hospital B', x: 1, y: 1 },
  requested: 820,
  accepted: 825,
  planned_departure: 840,
  departed: 842,
  arrived: null,
  ct_ready: null,
  manual_eta: 875,
  distance_km: 20,
  progress_km: 5,
  remaining_km: 15,
  position: null,
  speed_kmh: 50,
  traffic_delay_min: 0,
  eta: 880,
  eta_low: 876,
  eta_high: 884,
  predicted_ct_ready: 890,
  internal_prep_min: 8,
  pre_registered: true,
  buffer_reserved: false,
  fhir_service_request_id: null,
  fhir_task_id: null,
  clinical_summary: null,
  ...over,
});

const prealert: EmergencySnapshot = {
  id: 14,
  code: 'ER-014',
  type: 'trauma',
  status: 'received',
  source: 'ems',
  prealert: true,
  expected_door: 868,
  arrived: null,
  readiness: [
    { kind: 'screening', label: 'Contrast screen', state: 'done', note: null, est_min: null, can_waive: false },
    { kind: 'lab_egfr', label: 'eGFR', state: 'not_awaited', note: null, est_min: null, can_waive: false },
    { kind: 'iv_cannulation', label: 'IV line', state: 'pending', note: null, est_min: 5, can_waive: false },
  ],
  door: 868,
  case_type: null,
  recommended_machine: null,
  proposed_plan_id: null,
  approved_plan_id: null,
  predicted_door_to_ct: null,
  actual_door_to_ct: null,
  exam_id: 99,
  pseudo_id: 'PX-ER14',
  protocol: 'brain',
  exam_status: null,
  machine_id: null,
};

const snap = {
  scope: 'department',
  clock: { service_day: '2026-12-20', minute: 860, label: '14:20', iso: '', running: true, speed: 1, scenario: 'normal', seed: 1, lane_assist: false, timezone: 'Asia/Bangkok' },
  schedule: { active_version: 3, active_plan_id: 3, pending: [] },
  machines: [
    { id: 'CT-1', name: 'CT-1 Fast-Track' },
    { id: 'CT-2', name: 'CT-2 Complex' },
  ],
  queue: {
    'CT-1': [q(2, exam(2, 'PX-BBBB', { protocol_label: 'CT Brain', contrast: false }), 885), q(1, exam(1, 'PX-AAAA'), 870)],
    'CT-2': [],
  },
  prep: { bays: [], upcoming: [] },
  transfers: [transfer({}), transfer({ id: 6, code: 'TR-006', status: 'scanned', exam_id: 78, pseudo_id: 'PX-TR06' }), transfer({ id: 7, code: 'TR-007', status: 'accepted', departed: null, manual_eta: null, eta: 900, exam_id: 79, pseudo_id: 'PX-TR07' })],
  emergencies: [prealert],
  kpis: {},
  events: [],
  notifications: { unread_by_audience: {} },
} as unknown as Snapshot;

describe('DowntimeSheet', () => {
  it('stamps the time of the data and tells staff to check it against the live list', () => {
    render(<DowntimeSheet snapshot={snap} printedAt="14:31" />);
    expect(screen.getByText(/as of 14:20/)).toBeTruthy();
    expect(screen.getByText(/check against the live list when the system is back/i)).toBeTruthy();
    expect(screen.getByText(/Printed 14:31/)).toBeTruthy();
  });

  it('lists each room queue in approved order with blank columns to fill by hand', () => {
    render(<DowntimeSheet snapshot={snap} printedAt="14:31" />);
    const room = screen.getByRole('table', { name: /CT-1/ });
    const rows = within(room).getAllByRole('row');
    expect(within(room).getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['#', 'Patient', 'Exam', 'Contrast', 'Planned start', 'Arrived', 'Scan start', 'Initials']);
    expect(rows[1].textContent).toContain('PX-AAAA');
    expect(rows[1].textContent).toContain('14:30');
    expect(rows[2].textContent).toContain('PX-BBBB');
    expect(rows[2].textContent).toContain('CT Brain');
    expect(screen.getByRole('table', { name: /CT-2/ })).toBeTruthy();
    expect(screen.getByText(/No patients queued/)).toBeTruthy();
  });

  it('lists incoming patients with where the arrival time came from and readiness in words', () => {
    render(<DowntimeSheet snapshot={snap} printedAt="14:31" />);
    const inc = screen.getByRole('table', { name: /Incoming/ });
    const text = inc.textContent ?? '';
    expect(text).toContain('TR-005');
    expect(text).toContain('Hospital D');
    expect(text).toContain('14:35');
    expect(text).toContain('entered by staff');
    expect(text).toContain('TR-007');
    expect(text).toContain('15:00');
    expect(text).toContain('estimated');
    expect(text).not.toContain('TR-006');
    expect(text).toContain('ER-014');
    expect(text).toContain('1 ready, 1 not awaited, 1 waiting');
  });
});
