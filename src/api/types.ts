// ─────────────────────────────────────────────────────────────────────────────
// Typed contracts for the Smart CT Flow backend (FastAPI, /api/v1). Times are
// "minutes since local midnight" (Asia/Bangkok) unless the field name ends in
// `_at` / is an ISO string. All data served by the backend is synthetic.
// ─────────────────────────────────────────────────────────────────────────────

/** A CT room id from the server (`GET /machines`): CT-1 and CT-2 always, plus any room the department added. */
export type ApiMachineId = string;
export type ApiProtocol = 'brain' | 'chest' | 'abdomen' | 'cta';
export type ApiMobility = 'ambulatory' | 'wheelchair' | 'stretcher' | 'icu';
export type ApiCategory = 'OPD' | 'IPD' | 'ICU' | 'ER' | 'TRANSFER';
export type ApiEmergencyType = 'stroke' | 'trauma' | 'pulmonary_embolism' | 'acute_abdomen';
export type Role = 'admin' | 'radiologist' | 'radiologic_technologist' | 'nurse' | 'er_staff' | 'transfer_coordinator' | 'analyst';

export interface AuthUser {
  id: number;
  username: string;
  full_name: string;
  role: Role;
  hospital: string | null;
  hospital_role?: 'referring' | 'receiving' | null;
  is_active: boolean;
  permissions: string[];
  audiences: string[];
  /** Minutes without activity before this browser signs itself out (department setting). */
  idle_signout_min?: number;
  /** Present for a browser (cookie) session: the token every change request must echo in X-CSRF-Token. */
  csrf_token?: string;
}

/** Browser sign-in: the session token is in an HttpOnly cookie the page cannot read; only the CSRF token is returned. */
export interface LoginResponse {
  token_type: 'cookie';
  csrf_token: string;
  expires_in: number;
  user: AuthUser;
}

export interface PrepTaskBrief {
  kind: string;
  status: 'pending' | 'in_progress' | 'done' | 'waived';
  required: boolean;
  bay: number | null;
  est_min: number;
  started: number | null;
  completed: number | null;
}

export interface ExamBrief {
  exam_id: number;
  accession: string;
  pseudo_id: string;
  category: ApiCategory;
  protocol: ApiProtocol;
  protocol_label: string;
  contrast: boolean;
  mobility: ApiMobility;
  isolation: boolean;
  priority: 1 | 2 | 3;
  is_emergency: boolean;
  status: string;
  machine_id: ApiMachineId | null;
  preferred_lane: 'fast_track' | 'complex';
  arrived: number | null;
  ready: number | null;
  room_in: number | null;
  scan_start: number | null;
  scan_end: number | null;
  room_out: number | null;
  expected_arrival: number | null;
  appointment: number | null;
  est_p50: number | null;
  est_p80: number | null;
  est_p90: number | null;
  rerouted: boolean;
  tasks: PrepTaskBrief[];
}

export interface CurrentExam extends ExamBrief {
  predicted_room_ready: number;
  predicted_room_ready_p90: number;
  remaining_scan_min: number;
  predicted_scan_end: number;
}

export interface QueueItem extends ExamBrief {
  position: number;
  queue_status: 'waiting' | 'called' | 'started' | 'removed';
  lane_assist: boolean;
  planned_start: number | null;
  projected_start: number | null;
  projected_end: number | null;
  wait_so_far: number | null;
  plan_id: number | null;
}

export interface MachineSnapshot {
  id: ApiMachineId;
  name: string;
  lane: 'fast_track' | 'complex';
  status: 'available' | 'down' | 'maintenance';
  phase: 'idle' | 'positioning' | 'scanning' | 'turnover' | 'down';
  row_version: number;
  staff_ready: boolean;
  down_reason: string | null;
  down_until: number | null;
  current: CurrentExam | null;
  next: QueueItem | null;
  queue_length: number;
  completed_today: number;
  overflow_in: number;
  available_at: number;
  available_p90: number;
  speed_factor: number;
  icu_capable: boolean;
  /** DICOM: the room's station AE title and whether its scanner (MPPS) or the simulation drives it. */
  scanner?: ScannerInfo;
}

export interface ScannerInfo {
  ae_title: string;
  progress_source: 'simulation' | 'modality';
  unscheduled_in_progress: boolean;
  /** A procedure the scanner started and has not ended, which staff may release ("Room free"). */
  release?: RoomRelease | null;
  /** Minutes past the time the open procedure should have ended (null while it may still be running). */
  overdue_min?: number | null;
}

export interface RoomRelease {
  kind: 'session' | 'unscheduled';
  exam_id: number | null;
  pseudo_id: string | null;
  /** Simulated minute the procedure started. */
  since: number;
}

/** The DICOM gateway (Modality Worklist + MPPS) as the live snapshot reports it. */
export interface DicomGatewayInfo {
  listening: boolean;
  ae_title: string;
  port: number;
}

export interface HospitalRef {
  id: number;
  code: string;
  name: string;
  x: number;
  y: number;
}

export type TransferStatusApi = 'requested' | 'accepted' | 'patient_ready' | 'departed' | 'arrived' | 'ct_ready' | 'scanned' | 'cancelled';

export type AcceptanceChannel = 'phone' | 'teleconsult' | 'line' | 'moph_refer' | 'in_person' | 'other';
export type TransferMilestoneKey = 'requested' | 'accepted' | 'patient_ready' | 'departed' | 'arrived' | 'ct_ready' | 'cancelled';

export interface DualTimestamp {
  happened: number | null;
  happened_at: string | null;
  recorded: number | null;
  recorded_at: string | null;
  lag_min: number | null;
}

export interface TransferSnapshot {
  id: number;
  code: string;
  status: TransferStatusApi;
  urgency: 'urgent' | 'semi_urgent';
  exam_id: number;
  pseudo_id: string;
  protocol: ApiProtocol;
  contrast: boolean;
  priority?: 1 | 2 | 3 | null;
  referring: HospitalRef;
  receiving: HospitalRef;
  requested: number | null;
  accepted: number | null;
  accepting_physician?: string | null;
  acceptance_channel?: AcceptanceChannel | string | null;
  accepted_by_id?: number | null;
  planned_departure: number | null;
  patient_ready?: number | null;
  departed: number | null;
  arrived: number | null;
  ct_ready: number | null;
  cancelled?: number | null;
  cancel_reason?: string | null;
  manual_eta?: number | null;
  manual_eta_note?: string | null;
  timestamps?: Partial<Record<TransferMilestoneKey, DualTimestamp>>;
  distance_km: number;
  progress_km: number;
  remaining_km: number;
  position: [number, number] | null;
  route?: [number, number][];
  speed_kmh: number | null;
  traffic_delay_min: number;
  eta: number | null;
  eta_low: number | null;
  eta_high: number | null;
  predicted_ct_ready: number | null;
  internal_prep_min: number | null;
  pre_registered: boolean;
  buffer_reserved: boolean;
  fhir_service_request_id: string | null;
  fhir_task_id: string | null;
  clinical_summary: string | null;
}

export type ReadinessKind = 'screening' | 'lab_egfr' | 'iv_cannulation' | 'team_briefed';
export type ReadinessState = 'ready' | 'pending' | 'in_progress' | 'done' | 'waived' | 'not_awaited' | 'not_needed';

export interface ReadinessItem {
  kind: ReadinessKind;
  label: string;
  state: ReadinessState;
  note: string | null;
  est_min: number | null;
  can_waive: boolean;
}

export type EmergencySource = 'ed' | 'ems' | 'referral';

/** At the ED door now (no eta_min), or announced before arrival, with what is known of CT readiness. */
export interface EmergencyArrival {
  eta_min?: number | null;
  source?: EmergencySource | null;
  iv_in_situ?: boolean | null;
  contrast_screened?: boolean | null;
  egfr_available?: boolean | null;
}

export interface EmergencySnapshot {
  id: number;
  code: string;
  type: ApiEmergencyType;
  label?: string;
  status: 'received' | 'proposed' | 'approved' | 'rejected' | 'in_scan' | 'completed' | 'cancelled';
  source?: EmergencySource;
  prealert?: boolean;
  prealert_at?: number | null;
  expected_door?: number | null;
  arrived?: number | null;
  eta_in_min?: number | null;
  readiness?: ReadinessItem[];
  ed_readiness_min?: number;
  stand_down_reason?: string | null;
  /** Department minute the current wait for approval began; null once the routing is decided. */
  awaiting_since?: number | null;
  /** The department's time: the alert repeats each time the routing has waited this many minutes. */
  approval_escalate_min?: number | null;
  at_risk?: boolean;
  contrast?: boolean | null;
  door: number;
  door_clock?: string;
  case_type: 'case1' | 'case2' | 'single' | 'both_idle' | null;
  recommended_machine: ApiMachineId | null;
  proposed_plan_id: number | null;
  approved_plan_id: number | null;
  predicted_door_to_ct: number | null;
  actual_door_to_ct: number | null;
  exam_id: number;
  pseudo_id: string | null;
  protocol: ApiProtocol | null;
  exam_status: string | null;
  machine_id: ApiMachineId | null;
  analysis?: RoutingAnalysis;
}

export interface MachineOption {
  machine_id: ApiMachineId;
  compatible: boolean;
  reason: string | null;
  busy: boolean;
  active_label: string | null;
  active_phase: string | null;
  remaining_scan_min: number;
  remaining_total_p50: number;
  remaining_total_p90: number;
  available_at: number;
  available_p90: number;
  changeover_min: number;
  in_room_setup_min: number;
  transport_min: number;
  staff_ready: boolean;
  preferred_lane: boolean;
  uncertainty_min: number;
  room_in_at: number;
  scan_start_p50: number;
  door_to_ct_p50: number;
  door_to_ct_p90: number;
  readiness_penalty: number;
  emergencies_ahead?: number;
}

export interface RoutingAnalysis {
  case_type: 'case1' | 'case2' | 'single' | 'both_idle';
  recommended_machine: ApiMachineId | null;
  rationale: string[];
  options: MachineOption[];
  similarity_threshold: number;
  tie_tolerance: number;
  optimizer_machine?: ApiMachineId;
  optimizer_room_in?: number;
  optimizer_scan_start?: number;
  agrees_with_analysis?: boolean;
  forced_machine?: ApiMachineId | null;
}

export interface Kpis {
  total_scheduled: number;
  completed: number;
  remaining: number;
  in_progress: number;
  emergencies_total: number;
  emergencies_completed: number;
  emergencies_pending_approval: number;
  avg_wait_min: number;
  p90_wait_min: number;
  avg_door_to_ct_min: number | null;
  utilization: Record<ApiMachineId, number>;
  throughput_per_hour: number;
  bottleneck: { stage: string; label: string; mean: number; p90: number; target: number; score: number } | null;
  est_finish: number | null;
  targets?: EmergencyTargets;
}

/** Today's emergencies against the department's own targets. */
export interface EmergencyTargets {
  door_to_ct_target_min: number;
  ct_within_target_min: number;
  total: number;
  scanned: number;
  door_to_ct_met: number;
  ct_within_met: number;
  median_door_to_ct_min: number | null;
  prealerted: number;
  stood_down: number;
  at_risk: { code: string; predicted_door_to_ct: number }[];
}

export interface DepartmentSettings {
  opening_min: number;
  closing_min: number;
  opening: string;
  closing: string;
  door_to_ct_target_min: number;
  ct_within_target_min: number;
  row_version: number;
  defaults: { opening_min: number; closing_min: number; door_to_ct_target_min: number; ct_within_target_min: number };
  /** Shared computers sign themselves out after this many idle minutes (5–120). */
  idle_signout_min?: number;
  /** An emergency routing waiting this many minutes for approval repeats its alert (1–30). */
  approval_escalate_min?: number;
  /** What each pathway waits for before contrast; set by the radiologist (department rules page). */
  readiness_rules?: Record<Pathway, ReadinessRule>;
  readiness_rule_defaults?: Record<Pathway, ReadinessRule>;
  /** False until the department has saved its own rules: the defaults are this prototype's assumptions. */
  readiness_rules_confirmed?: boolean;
  /** Added to the referral message: the IV the department asks for, in the department's words. */
  iv_request_text?: string | null;
  updated_by?: string | null;
  updated_at?: string | null;
}

export type Pathway = 'stroke' | 'trauma' | 'pulmonary_embolism' | 'acute_abdomen' | 'referral_urgent' | 'referral_semi_urgent';
export interface ReadinessRule { await_egfr: boolean; hold_until: 'reported' | 'checked' }

export type FactKey = 'prev_contrast_reaction' | 'kidney_risk' | 'egfr' | 'iv_line' | 'weight' | 'outside_imaging';
export type FactState = 'not_known' | 'not_awaited' | 'reported' | 'checked' | 'differs';
export type Channel = 'phone' | 'line' | 'radio' | 'paper' | 'patient' | 'crew' | 'ed' | 'moph_refer';
export type FactValue =
  | 'yes' | 'no' | 'unknown'
  | { value: number; test_date: string | null }
  | { text: string }
  | { kg: number }
  | { none: true };

/** One line of the readiness card: what is known, who said so, how, and whether it was checked. */
export interface CaseFact {
  key: FactKey;
  label: string;
  state: FactState;
  value: FactValue | null;
  reported_value: FactValue | null;
  channel: Channel | null;
  source_note: string | null;
  happened_at: string | null;
  recorded_at: string | null;
  recorded_by: string | null;
  checked_by: string | null;
  checked_at: string | null;
  ack_by: string | null;
  ack_at: string | null;
  needs_ack: boolean;
}

export interface CaseTimelineItem {
  what: string;
  happened_at: string | null;
  recorded_at: string | null;
  by: string | null;
  role: string | null;
  how: string | null;
  detail: Record<string, unknown> | null;
}

/** `GET /cases/{kind}/{id}`: one referral or emergency as its readiness card shows it. */
export interface CaseView {
  kind: 'transfer' | 'emergency';
  id: number;
  code: string;
  status: string;
  urgency?: string;
  type?: string;
  pseudo_id: string | null;
  from: string | null;
  protocol: string | null;
  contrast: boolean | null;
  accepting_physician?: string | null;
  acceptance_channel?: string | null;
  eta: number | null;
  eta_source: 'staff' | 'estimated' | null;
  arrived: number | null;
  pathway: Pathway;
  rule: ReadinessRule;
  facts: CaseFact[];
  outside_imaging_decision: { choice: 'use' | 'repeat'; reason: string | null; by: string | null; at: string | null } | null;
  timeline: CaseTimelineItem[];
}

export interface CaseAuditItem { id: number; at: string | null; user: string | null; role: string | null; action: string; detail: Record<string, unknown> | null }

export interface ReferralMessage { message: string; template: string; code: string }
/** `already_checked`: items already compared with the original, which a reply can no longer change. */
export interface ReplyPreview { code: string; departed: string | null; fields: Partial<Record<FactKey, FactValue | null>>; already_checked?: FactKey[] }

/** A CT room as `GET /machines` returns it: the local facts a department adjusts (`PUT /machines/{id}/settings`). */
export interface MachineInfo {
  id: string;
  name: string;
  lane: string;
  status: string;
  transport_from_ed_min: number;
  staff_ready: boolean;
  injector_prime_min: number;
  max_weight_kg: number;
  icu_capable: boolean;
  row_version: number;
  /** CT-1 and CT-2, the reference rooms: never removed. Rooms the department added are not. */
  reference?: boolean;
}

/** `POST /machines`: a new room works like its lane's reference room (CT-1 fast-track, CT-2 complex). */
export interface NewRoom {
  id: string;
  name: string;
  lane: 'fast_track' | 'complex';
  ae_title: string;
}

export type MachineSettings = Pick<MachineInfo, 'transport_from_ed_min' | 'staff_ready' | 'injector_prime_min' | 'max_weight_kg' | 'icu_capable'>;

export interface HoldoutMetrics {
  n: number;
  mae_min: number;
  bias_min: number;
  p80_coverage: number;
  p90_coverage: number;
}

/** `POST /ai/calibration-import/preview`: a department's past room times, fitted on the earlier 70% and checked on the later 30%. */
export interface CalibrationReport {
  rows: { read: number; used: number; skipped: Record<string, number> };
  ignored_columns: string[];
  split: { fit: number; holdout: number; first: string; fit_until: string; holdout_from: string; last: string };
  factors: Record<string, number>;
  spread: Record<string, number>;
  per_protocol: Record<string, { n_fit: number; median_ratio: number; factor: number; n_holdout: number; holdout_mae_current?: number; holdout_mae_imported?: number }>;
  holdout: { current: HoldoutMetrics; imported: HoldoutMetrics };
  better_on_holdout: boolean;
  p90_tolerance: number;
  applied: boolean;
  note: string;
  /** The model the check (and the factors above) refer to: the one in use. */
  model: ImportModelRef;
  /** The baseline's own fit: always applied, it is the starting point of live recalibration. */
  baseline: { factors: Record<string, number>; spread: Record<string, number> };
}

export type ImportModelRef = { kind: 'baseline' } | { kind: 'trained'; version_id: number | null; label?: string };

export interface CalibrationImportSummary {
  version_id: number;
  version: string;
  applied_at: string;
  rows: number;
  fit: number;
  holdout: number;
  note: string | null;
  factors: Record<string, number>;
  date_range: [string, string] | null;
  /** How the import did on its own later 30% when it was applied. */
  holdout_check: { current: HoldoutMetrics; imported: HoldoutMetrics } | null;
  checked_against: ImportModelRef;
  tuned_models: ImportModelRef[];
  /** False when a trained model activated after the import is in use: the import does not adjust it. */
  active_model_tuned: boolean;
}

export interface OpEvent {
  id: number;
  kind: string;
  category: 'queue' | 'prep' | 'machine' | 'emergency' | 'transfer' | 'schedule' | 'system' | string;
  machine_id: ApiMachineId | null;
  exam_id: number | null;
  message: string;
  payload: Record<string, unknown>;
  sim_at: string;
  happened_at?: string;
  recorded_at?: string;
  clock: string;
  recorded_clock?: string;
  entry_lag_min?: number;
  minute: number;
  recorded_minute?: number;
}

export interface PendingPlan {
  id: number;
  version: number;
  kind: string;
  reason: string;
  emergency_case_id: number | null;
  based_on_version: number | null;
  affected: number;
  delayed_count?: number;
  avg_delay_min?: number;
  max_delay_min?: number;
  moved_count?: number;
}

export interface Snapshot {
  scope?: 'department' | 'referring';
  clock: {
    service_day: string;
    minute: number;
    label: string;
    iso: string;
    running: boolean;
    speed: number;
    scenario: string;
    seed: number;
    lane_assist: boolean;
    timezone: string;
  };
  schedule: { active_version: number; active_plan_id: number | null; pending: PendingPlan[] };
  machines: MachineSnapshot[];
  queue: Record<ApiMachineId, QueueItem[]>;
  prep: { bays: { bay: number; exam_id: number | null; pseudo_id?: string; task?: string; started?: number | null; expected_end?: number }[]; upcoming: (ExamBrief & { projected_start: number | null })[] };
  transfers: TransferSnapshot[];
  emergencies: EmergencySnapshot[];
  kpis: Kpis;
  events: OpEvent[];
  notifications: { unread_by_audience: Record<string, number> };
  dicom?: DicomGatewayInfo;
}

export interface PlanChanges {
  affected_count: number;
  delayed_count: number;
  earlier_count: number;
  moved_count: number;
  avg_delay_min: number;
  max_delay_min: number;
  total_delay_patient_min: number;
  affected?: { exam_id: number; label: string; priority: number; from_machine: string | null; to_machine: string; old_start: string | null; new_start: string; shift_min: number | null; moved_machine: boolean }[];
  added?: { exam_id: number; label: string; machine_id: string; start: string; is_emergency: boolean }[];
}

export interface PlanSummary {
  id: number;
  version: number;
  kind: string;
  status: 'proposed' | 'active' | 'superseded' | 'rejected' | 'expired';
  reason: string;
  service_day: string;
  based_on_version: number | null;
  parent_plan_id: number | null;
  rollback_of_plan_id: number | null;
  emergency_case_id: number | null;
  created_at: string;
  sim_at: string;
  decided_at: string | null;
  content_hash: string;
  solver: Record<string, unknown>;
  changes: PlanChanges;
  metrics: Record<string, unknown>;
}

export interface EmergencyCaseResponse extends EmergencySnapshot {
  proposed_plan?: PlanSummary;
  idempotent_replay?: boolean;
}

export interface WhatIfOption {
  machine_id: ApiMachineId;
  compatible: boolean;
  reason?: string | null;
  door_to_ct_min?: number;
  room_in?: number;
  scan_start?: number;
  analysis?: MachineOption;
  changes?: PlanChanges;
  solver?: { status: string; solve_ms: number; window: number; notes: string[] };
}

export interface WhatIfResponse {
  dry_run: true;
  now: number;
  case_type: RoutingAnalysis['case_type'];
  recommended_machine: ApiMachineId | null;
  recommended_door_to_ct_min: number | null;
  rationale: string[];
  options: WhatIfOption[];
  best_door_to_ct_min: number | null;
  note: string;
}

export interface DurationComponent {
  name: string;
  phase: 'pre_scan' | 'scan' | 'turnover';
  median: number;
  sigma: number;
  p90: number;
}

export interface DurationPrediction {
  p50: number;
  p80: number;
  p90: number;
  mean: number;
  std: number;
  uncertainty: number;
  model: string;
  components: DurationComponent[];
  adjustments: Record<string, unknown>;
  phases: Record<string, { p50: number; p90: number }>;
  active_model?: string;
}

export interface EtaPrediction {
  now: number;
  phase: 'not_departed' | 'en_route' | 'arrived';
  remaining_km: number;
  speed_used_km_per_min: number;
  arrival_p50: number;
  arrival_low: number;
  arrival_high: number;
  ct_ready_p50: number;
  ct_ready_p80: number;
  ct_ready_p90: number;
  internal_prep: { total: number; [k: string]: unknown };
  notes: string[];
}

export interface ForecastResponse {
  model: string;
  start_hour: number;
  expected_total: number;
  hours: { hour: number; expected: number; p90_count: number; buffer_min: number }[];
  backtest: { mae_model: number; mae_naive_last_week: number; holdout_hours: number; daily_total_actual: number; daily_total_forecast: number };
  note: string;
}

export interface DesMetrics {
  avg_wait_min: number;
  p90_wait_min: number;
  avg_door_to_ct_min: number | null;
  operating_hours: number;
  throughput_per_hour: number;
  overtime_min: number;
  idle_min: number;
  avg_utilization: number;
  transfer_arrival_to_ct_min: number | null;
  [k: string]: unknown;
}

export interface SimulateResponse {
  config: Record<string, unknown>;
  fingerprint: string;
  traditional: { policy: string; metrics: DesMetrics; unserved: number[] };
  smart: { policy: string; metrics: DesMetrics; unserved: number[] };
  delta: Record<string, { traditional: number; smart: number; change: number; change_pct: number | null }>;
}

/** One metric's paired comparison over simulated days (smart minus traditional; negative = smart better). */
export interface BenefitMetricSummary {
  n: number;
  baseline_mean?: number;
  smart_mean?: number;
  diff_mean?: number;
  diff_ci95?: [number, number];
  daily_p10?: number;
  daily_p50?: number;
  daily_p90?: number;
  better_share?: number;
  worse_share?: number;
  pct_change?: number | null;
  pct_ci95?: [number, number] | null;
}

export type BenefitBaseline = 'strong' | 'typical';

export interface BenefitCoverage {
  duration_n: number;
  duration_p80: number | null;
  duration_p90: number | null;
  eta_n: number;
  eta_p80: number | null;
  eta_p90: number | null;
}

export interface BenefitSection {
  label: string;
  description?: string;
  bias?: number;
  summary: Record<BenefitBaseline, Record<string, BenefitMetricSummary>>;
  coverage: BenefitCoverage;
  /** per metric, each day's smart minus traditional (null when the day had no such event) */
  daily_diff: Record<BenefitBaseline, Record<string, (number | null)[]>>;
}

export interface BenefitStudy {
  meta: {
    source: 'stored' | 'live';
    days: number;
    seeds: [number, number];
    simulated_days: number;
    elapsed_s: number;
    unserved_total: number;
    synthetic_profile: string;
    synthetic_profile_current: string;
    metrics: Record<string, { label: string; unit: string; lower_is_better: boolean }>;
    baselines: Record<BenefitBaseline, { label: string; slot_min: number; triage_min: number; transport_min: number; direct_to_ct: boolean; prep_bay: boolean; idle_room_helps: boolean; transfer_preregistered: boolean; manual_replan_on_downtime: boolean; downtime_react_min: number }>;
  };
  scenarios: Record<string, BenefitSection>;
  sensitivity: Record<string, BenefitSection>;
}

export interface ProcessMiningResponse {
  patients: number;
  stages: { id: string; label: string; target: number; n: number; mean: number | null; p50: number | null; p90: number | null; score: number; bottleneck: boolean }[];
  bottleneck: string | null;
  window_min: number | null;
  category: string | null;
}

export interface NotificationItem {
  id: number;
  kind: string;
  audience: string;
  severity: 'info' | 'warning' | 'critical';
  title: string;
  body: string;
  exam_id: number | null;
  patient_id: number | null;
  transfer_id: number | null;
  occurrences: number;
  status: 'queued' | 'retrying' | 'delivered' | 'undelivered';
  attempts: number;
  created_at: string;
  sim_at: string | null;
  delivered_at: string | null;
  read_at: string | null;
  payload: Record<string, unknown>;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface SimulationState {
  service_day: string;
  sim_minute: number;
  clock: string;
  running: boolean;
  speed: number;
  scenario: string;
  seed: number;
  n_patients: number;
  lane_assist: boolean;
  engine_ticks: number;
  engine_error: string | null;
  script_pending: number;
}

export type WsMessage =
  | { type: 'hello'; data: { user: string | null; role: Role | null; audiences: string[] } }
  | { type: 'snapshot'; data: Snapshot }
  | { type: 'event'; data: OpEvent }
  | { type: 'notification'; audience: string; data: NotificationItem }
  | { type: 'pong' }
  | { type: string; data?: unknown };

export interface ShadowMetricComparison {
  operational: number | null;
  shadow: number | null;
  delta?: number | null;
}

export interface ShadowResult {
  id: number;
  created_at: string;
  mode: 'live_snapshot' | 'day_replay';
  strategy: string;
  service_day: string;
  sim_at: string;
  base_plan_id: number | null;
  config: Record<string, unknown>;
  operational_metrics: Record<string, unknown>;
  shadow_metrics: Record<string, unknown>;
  comparison: Record<string, ShadowMetricComparison | { moved_machine: number; shifted_5min: number }>;
  events_replayed: number;
  solver: { status?: string; solve_ms?: number; validation_errors?: unknown[] };
  committed: boolean;
  alternative_schedule_size: number;
}

export type ShadowRunRequest =
  | { mode: 'live_snapshot'; strategy: 'balanced' | 'throughput' | 'patient_first' | 'batching' | 'greedy' }
  | { mode: 'day_replay'; prep_bay: boolean; lane_splitting: boolean; eta_sync: boolean };

export interface HospitalInfo {
  code: string;
  name: string;
  role: 'referring' | 'receiving';
}

export interface TransferCreateBody {
  referring_code: string;
  protocol: ApiProtocol;
  contrast: boolean;
  mobility: 'ambulatory' | 'wheelchair' | 'stretcher' | 'icu';
  urgency: 'urgent' | 'semi_urgent';
  departure_in_min: number;
  clinical_summary?: string;
  happened_at_minute?: number;
}

export interface TransferAcceptBody {
  accepting_physician: string;
  channel?: AcceptanceChannel;
  note?: string;
  happened_at_minute?: number;
}

export interface TransferEtaUpdateBody {
  eta_min: number;
  note?: string;
  happened_at_minute?: number;
}

export interface TransferCancelBody {
  reason: string;
  happened_at_minute?: number;
}

export interface TransferEventTimeBody {
  note?: string;
  happened_at_minute?: number;
}

export interface MachineStatusBody {
  status: 'available' | 'down' | 'maintenance';
  reason?: string;
  expected_minutes?: number;
  expected_row_version?: number;
}

/** GET /ai/accuracy — live predicted-vs-actual room time plus how the active model is calibrated. */
export interface AccuracyReport {
  n: number;
  mae_p50_min?: number;
  bias_min?: number;
  coverage_p80?: number;
  coverage_p90?: number;
  targets?: { p80: number; p90: number };
  calibration?: { model: string; method: string; factors: Partial<Record<'p50' | 'p80' | 'p90', number>>; protocols_calibrated?: number };
  synthetic_holdout?: { active_model: string; active: { mae_p50: number; coverage_p80: number; coverage_p90: number; n: number } };
}

/** n cases, and their median and 90th percentile in minutes (null when n = 0). */
export interface MeasureStat { n: number; median_min: number | null; p90_min: number | null }

export type ProposalOutcomes = { proposed: number; approved: number; rejected: number; rolled_back: number; expired: number; waiting: number; decision: MeasureStat };
export type RoleDecisions = { approved: number; rejected: number; rolled_back: number };

/** `GET /analytics/approval-measures`: today's proposals, what was decided and how long emergencies waited. No patient data. */
export interface ApprovalMeasures {
  service_day: string;
  by_kind: Record<string, ProposalOutcomes>;
  emergency_wait: MeasureStat & { max_min: number | null; over_limit: number; limit_min: number };
  waiting_now: { n: number; longest_min: number | null };
  escalations: number;
  /** Emergency routings where staff forced a room other than the software's pick. */
  overrides: { proposed: number; approved: number };
  decisions_by_role: Record<string, RoleDecisions>;
  /** Approvals within `within_seconds` of the proposal (wall clock): a prompt to look, not proof of an unchecked approval. */
  quick_approvals: { approved: number; quick: number; within_seconds: number };
}

/** `GET /analytics/referral-measures`: today's referral and pre-alert measures, from happened-at times. No patient data. */
export interface ReferralMeasures {
  service_day: string;
  acceptance_to_arrival: MeasureStat;
  notice_before_arrival: { transfers: MeasureStat; prealerts: MeasureStat };
  door_to_ct: { emergencies: MeasureStat; transfers: MeasureStat };
  missing_on_arrival: { arrived: number; by_key: Record<FactKey, number> };
  reported_then_differed: number;
  outside_imaging: { use: number; repeat: number; repeat_reasons: string[] };
  overrides: { plans_rejected: number; emergency_forced_room: number };
}
