// HTTP client for the Smart CT Flow backend. Uses relative URLs (Vite dev proxy / nginx in Docker);
// override with VITE_API_BASE (e.g. http://localhost:8000) when serving the UI elsewhere.
import type {
  AccuracyReport,
  ApprovalMeasures,
  CaseAuditItem,
  CaseView,
  Channel,
  FactKey,
  FactValue,
  Pathway,
  ReadinessRule,
  ReferralMeasures,
  ReferralMessage,
  ReplyPreview,
  AuthUser,
  BenefitStudy,
  DepartmentSettings,
  CalibrationImportSummary,
  CalibrationReport,
  MachineInfo,
  MachineSettings,
  NewRoom,
  DurationPrediction,
  EmergencyArrival,
  EmergencyCaseResponse,
  EtaPrediction,
  ForecastResponse,
  HospitalInfo,
  MachineStatusBody,
  TransferAcceptBody,
  TransferCancelBody,
  TransferCreateBody,
  TransferEtaUpdateBody,
  TransferEventTimeBody,
  LoginResponse,
  NotificationItem,
  Page,
  ShadowResult,
  ShadowRunRequest,
  PlanSummary,
  ProcessMiningResponse,
  SimulateResponse,
  SimulationState,
  Snapshot,
  WhatIfResponse,
} from './types';

export const API_BASE: string = (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') ?? '';
const LEGACY_TOKEN_KEY = 'smartct.token'; // where earlier versions kept the bearer token

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

// The session token lives in an HttpOnly cookie set by the server: script in the page cannot read it. The page keeps
// only the session's CSRF token (in memory), which every change request echoes; a reload gets it back from /auth/me.
if (typeof sessionStorage !== 'undefined') sessionStorage.removeItem(LEGACY_TOKEN_KEY);
let csrf: string | null = null;
let pendingLogout: Promise<void> = Promise.resolve();
let onUnauthorized: (() => void) | null = null;

export const auth = {
  get csrf() {
    return csrf;
  },
  setCsrf(t: string | null) {
    csrf = t;
  },
  onUnauthorized(fn: (() => void) | null) {
    onUnauthorized = fn;
  },
};

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  idempotencyKey?: string;
  timeoutMs?: number;
  signal?: AbortSignal;
  /** Return the body as text (e.g. CSV) instead of parsing JSON; errors are still read as JSON. */
  text?: boolean;
}

export async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const ctrl = new AbortController();
  const timer = window.setTimeout(() => ctrl.abort(new DOMException('Request timed out', 'TimeoutError')), opts.timeoutMs ?? 20_000);
  opts.signal?.addEventListener('abort', () => ctrl.abort(opts.signal?.reason));
  const headers: Record<string, string> = { Accept: opts.text ? 'text/csv, application/json' : 'application/json' };
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
  const method = opts.method ?? 'GET';
  if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf;
  if (opts.idempotencyKey) headers['Idempotency-Key'] = opts.idempotencyKey;
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      credentials: 'include',
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      signal: ctrl.signal,
    });
  } catch (e) {
    const timedOut = e instanceof DOMException && (e.name === 'TimeoutError' || e.name === 'AbortError');
    throw new ApiError(0, timedOut ? 'timeout' : 'network_error', timedOut ? 'The server did not respond in time.' : 'Cannot reach the Smart CT Flow server.');
  } finally {
    window.clearTimeout(timer);
  }
  const text = await res.text();
  if (res.ok && opts.text) return text as T;
  const data = text ? safeJson(text) : null;
  if (!res.ok) {
    const err = (data as { error?: { code?: string; message?: string; details?: Record<string, unknown> } } | null)?.error;
    // /auth/* answers 401 when there is simply no session (first load, wrong password): not an expiry.
    if (res.status === 401 && !path.startsWith('/api/v1/auth/')) onUnauthorized?.();
    throw new ApiError(res.status, err?.code ?? `http_${res.status}`, err?.message ?? res.statusText ?? 'Request failed', err?.details ?? {});
  }
  return data as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return { error: { code: 'invalid_response', message: text.slice(0, 200) } };
  }
}

export const newIdempotencyKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);

const v1 = (p: string) => `/api/v1${p}`;
type CaseKind = 'transfer' | 'emergency';

export const api = {
  health: () => request<{ status: string; database: string; redis: boolean; sim_clock: number | null; disclaimer: string }>('/health', { timeoutMs: 4000 }),
  login: async (username: string, password: string) => {
    // A sign-out revokes every session of that user on the server: let one still on its way land first, or it would
    // revoke the session this sign-in creates (same person signing straight back in).
    await pendingLogout;
    const res = await request<LoginResponse>(v1('/auth/login'), { method: 'POST', body: { username, password, session: 'cookie' } });
    csrf = res.csrf_token;
    return res;
  },
  me: async () => {
    const u = await request<AuthUser>(v1('/auth/me'));
    if (u.csrf_token) csrf = u.csrf_token;
    return u;
  },
  logout: async () => {
    csrf = null;
    const done = request<null>(v1('/auth/logout'), { method: 'POST' });
    pendingLogout = done.then(
      () => undefined,
      () => undefined,
    );
    await done;
  },

  snapshot: () => request<Snapshot>(v1('/queue/snapshot')),
  simulationState: () => request<SimulationState>(v1('/simulation/state')),
  simStart: () => request<SimulationState>(v1('/simulation/start'), { method: 'POST' }),
  simPause: () => request<SimulationState>(v1('/simulation/pause'), { method: 'POST' }),
  simSpeed: (speed: number) => request<SimulationState>(v1('/simulation/speed'), { method: 'PUT', body: { speed } }),
  simAdvance: (minutes: number) => request<SimulationState>(v1('/simulation/advance'), { method: 'POST', body: { minutes }, timeoutMs: 60_000 }),
  simReset: (scenario: string, running = true) =>
    request<{ scenario: string; description: string; patients: number }>(v1('/simulation/reset'), { method: 'POST', body: { scenario, running }, timeoutMs: 120_000 }),
  scenarios: () => request<Record<string, { description: string; patients: number }>>(v1('/simulation/scenarios')),

  emergencyWhatIf: (emergency_type: string, arrival: EmergencyArrival = {}) =>
    request<WhatIfResponse>(v1('/emergencies/what-if'), { method: 'POST', body: { emergency_type, ...arrival }, timeoutMs: 45_000 }),
  createEmergency: (emergency_type: string, force_machine: string | null, key: string, arrival: EmergencyArrival = {}) =>
    request<EmergencyCaseResponse>(v1('/emergencies'), { method: 'POST', body: { emergency_type, force_machine, ...arrival }, idempotencyKey: key, timeoutMs: 45_000 }),
  emergencyArrived: (id: number) => request<EmergencyCaseResponse>(v1(`/emergencies/${id}/arrived`), { method: 'POST' }),
  emergencyEta: (id: number, eta_min: number) => request<EmergencyCaseResponse>(v1(`/emergencies/${id}/eta`), { method: 'POST', body: { eta_min }, timeoutMs: 45_000 }),
  emergencyReadiness: (id: number, kind: string, action: 'done' | 'waive', note?: string) =>
    request<EmergencyCaseResponse>(v1(`/emergencies/${id}/readiness/${kind}`), { method: 'POST', body: { action, note }, timeoutMs: 45_000 }),
  emergencyStandDown: (id: number, reason: string) => request<EmergencyCaseResponse>(v1(`/emergencies/${id}/stand-down`), { method: 'POST', body: { reason } }),
  departmentSettings: () => request<DepartmentSettings>(v1('/department/settings')),
  caseView: (kind: CaseKind, id: number) => request<CaseView>(v1(`/cases/${kind}/${id}`)),
  caseAudit: (kind: CaseKind, id: number) => request<{ items: CaseAuditItem[] }>(v1(`/cases/${kind}/${id}/audit`)),
  reportFact: (kind: CaseKind, id: number, key: FactKey, body: { value: FactValue; channel: Channel; note?: string; happened_at_minute?: number }) =>
    request<CaseView>(v1(`/cases/${kind}/${id}/readiness/${key}/report`), { method: 'POST', body }),
  checkFact: (kind: CaseKind, id: number, key: FactKey, body: { matches: boolean; original_value?: FactValue }) =>
    request<CaseView>(v1(`/cases/${kind}/${id}/readiness/${key}/check`), { method: 'POST', body }),
  acknowledgeFact: (kind: CaseKind, id: number, key: FactKey) =>
    request<CaseView>(v1(`/cases/${kind}/${id}/readiness/${key}/acknowledge`), { method: 'POST' }),
  outsideImagingDecision: (kind: CaseKind, id: number, choice: 'use' | 'repeat', reason?: string) =>
    request<CaseView>(v1(`/cases/${kind}/${id}/outside-imaging/decision`), { method: 'POST', body: { choice, reason: reason || undefined } }),
  referralMessage: (id: number) => request<ReferralMessage>(v1(`/transfers/${id}/message`)),
  markMessageSent: (id: number, channel: Channel) => request<unknown>(v1(`/transfers/${id}/message/sent`), { method: 'POST', body: { channel } }),
  previewReply: (id: number, text: string) => request<ReplyPreview>(v1(`/transfers/${id}/reply/preview`), { method: 'POST', body: { text } }),
  saveReply: (id: number, text: string, confirm: FactKey[], departed_confirmed: boolean) =>
    request<{ saved: FactKey[]; departed: string | null }>(v1(`/transfers/${id}/reply`), { method: 'POST', body: { text, confirm, departed_confirmed } }),
  referralMeasures: () => request<ReferralMeasures>(v1('/analytics/referral-measures')),
  approvalMeasures: () => request<ApprovalMeasures>(v1('/analytics/approval-measures')),
  machines: () => request<MachineInfo[]>(v1('/machines')),
  addRoom: (body: NewRoom) => request<MachineInfo>(v1('/machines'), { method: 'POST', body }),
  removeRoom: (id: string) => request<null>(v1(`/machines/${encodeURIComponent(id)}`), { method: 'DELETE' }),
  calibrationImport: () => request<CalibrationImportSummary | null>(v1('/ai/calibration-import')),
  calibrationSample: () => request<string>(v1('/ai/calibration-import/sample'), { text: true }),
  previewCalibrationImport: (csv: string) => request<CalibrationReport>(v1('/ai/calibration-import/preview'), { method: 'POST', body: { csv }, timeoutMs: 60_000 }),
  applyCalibrationImport: (csv: string, note?: string) =>
    request<CalibrationReport & { version_id: number; version: string }>(v1('/ai/calibration-import/apply'), { method: 'POST', body: { csv, note: note || undefined }, timeoutMs: 60_000 }),
  removeCalibrationImport: () => request<{ removed: boolean }>(v1('/ai/calibration-import/active'), { method: 'DELETE' }),
  updateMachineSettings: (id: string, body: MachineSettings & { expected_row_version: number }) =>
    request<MachineInfo>(v1(`/machines/${id}/settings`), { method: 'PUT', body }),
  updateDepartmentSettings: (body: Partial<Pick<DepartmentSettings, 'opening_min' | 'closing_min' | 'door_to_ct_target_min' | 'ct_within_target_min' | 'idle_signout_min' | 'approval_escalate_min' | 'iv_request_text'>> & { readiness_rules?: Partial<Record<Pathway, ReadinessRule>>; expected_version?: number }) =>
    request<DepartmentSettings>(v1('/department/settings'), { method: 'PUT', body }),
  approveEmergency: (id: number, expected_active_version: number, key: string, comment?: string) =>
    request<EmergencyCaseResponse>(v1(`/emergencies/${id}/approve`), { method: 'POST', body: { expected_active_version, comment }, idempotencyKey: key }),
  previewEmergency: (id: number, force_machine: string | null = null) =>
    request<EmergencyCaseResponse>(v1(`/emergencies/${id}/preview`), { method: 'POST', body: { force_machine }, timeoutMs: 45_000 }),
  rejectEmergency: (id: number, reason: string) => request<EmergencyCaseResponse>(v1(`/emergencies/${id}/reject`), { method: 'POST', body: { reason } }),

  plan: (id: number) => request<PlanSummary & { assignments: unknown[] }>(v1(`/scheduler/plans/${id}`)),
  plans: (limit = 20) => request<Page<PlanSummary>>(v1(`/scheduler/plans?limit=${limit}`)),
  rollbackPlan: (id: number, expected_active_version: number, reason: string, key: string) =>
    request<PlanSummary>(v1(`/scheduler/plans/${id}/rollback`), { method: 'POST', body: { expected_active_version, reason }, idempotencyKey: key, timeoutMs: 45_000 }),
  approvePlan: (id: number, expected_active_version: number, key: string, comment?: string) =>
    request<PlanSummary>(v1(`/scheduler/plans/${id}/approve`), { method: 'POST', body: { expected_active_version, comment }, idempotencyKey: key }),
  rejectPlan: (id: number, reason: string) => request<PlanSummary>(v1(`/scheduler/plans/${id}/reject`), { method: 'POST', body: { reason } }),
  optimize: (reason: string) => request<PlanSummary>(v1('/scheduler/optimize'), { method: 'POST', body: { reason }, timeoutMs: 45_000 }),

  setExamPriority: (examId: number, priority: 1 | 2 | 3, reason: string) =>
    request<unknown>(v1(`/examinations/${examId}/priority`), { method: 'PUT', body: { priority, reason } }),
  hospitals: () => request<HospitalInfo[]>(v1('/transfers/hospitals')),
  createTransfer: (body: TransferCreateBody, key: string) =>
    request<{ id: number; code: string }>(v1('/transfers'), { method: 'POST', body, idempotencyKey: key, timeoutMs: 45_000 }),
  transferPatientReady: (id: number, body?: TransferEventTimeBody) =>
    request<unknown>(v1(`/transfers/${id}/patient-ready`), { method: 'POST', body }),
  setMachineStatus: (id: string, body: MachineStatusBody, key: string) =>
    request<{ proposed_plan: { version: number } | null }>(v1(`/machines/${id}/status`), { method: 'PUT', body, idempotencyKey: key, timeoutMs: 45_000 }),
  setProgressSource: (id: string, source: 'simulation' | 'modality') =>
    request<{ machine: unknown }>(v1(`/machines/${id}/progress-source`), { method: 'PUT', body: { source } }),
  /** Room free: the scanner never reported the end; `exam_id` is who the room showed (null: unscheduled). */
  releaseRoom: (id: string, exam_id: number | null, outcome: 'scanned' | 'not_scanned') =>
    request<{ released: string }>(v1(`/machines/${id}/release`), { method: 'POST', body: { exam_id, outcome } }),
  acceptTransfer: (id: number, body: TransferAcceptBody) =>
    request<unknown>(v1(`/transfers/${id}/accept`), { method: 'POST', body, timeoutMs: 45_000 }),
  departTransfer: (id: number, body?: TransferEventTimeBody) =>
    request<unknown>(v1(`/transfers/${id}/depart`), { method: 'POST', body }),
  updateTransferEta: (id: number, body: TransferEtaUpdateBody) =>
    request<unknown>(v1(`/transfers/${id}/eta`), { method: 'POST', body, timeoutMs: 45_000 }),
  arriveTransfer: (id: number, body?: TransferEventTimeBody) =>
    request<unknown>(v1(`/transfers/${id}/arrived`), { method: 'POST', body }),
  cancelTransfer: (id: number, body: TransferCancelBody) =>
    request<unknown>(v1(`/transfers/${id}/cancel`), { method: 'POST', body }),
  reportTraffic: (id: number, delay_min: number) => request<unknown>(v1(`/transfers/${id}/traffic`), { method: 'POST', body: { delay_min } }),
  transferEta: (id: number) => request<EtaPrediction & { transfer_id: number }>(v1(`/transfers/${id}/eta`)),

  predictDuration: (body: Record<string, unknown>) => request<DurationPrediction>(v1('/ai/predict/duration'), { method: 'POST', body }),
  predictEta: (body: Record<string, unknown>) => request<EtaPrediction>(v1('/ai/predict/eta'), { method: 'POST', body }),
  forecast: (hours = 12) => request<ForecastResponse>(v1(`/ai/forecast/emergencies?hours=${hours}`)),
  accuracy: () => request<AccuracyReport>(v1('/ai/accuracy')),

  simulate: (body: Record<string, unknown>) => request<SimulateResponse>(v1('/analytics/simulate'), { method: 'POST', body, timeoutMs: 60_000 }),
  benefit: () => request<BenefitStudy>(v1('/analytics/benefit')),
  rerunBenefit: (days: number, firstSeed: number) => request<BenefitStudy>(v1('/analytics/benefit/run'), { method: 'POST', body: { days, first_seed: firstSeed }, timeoutMs: 120_000 }),
  processMining: (windowMin?: number) => request<ProcessMiningResponse>(v1(`/analytics/process-mining${windowMin ? `?window_min=${windowMin}` : ''}`)),

  shadowRun: (body: ShadowRunRequest) => request<ShadowResult>(v1('/shadow/run'), { method: 'POST', body, timeoutMs: 120_000 }),
  shadowResults: (limit = 5) => request<Page<ShadowResult>>(v1(`/shadow/results?limit=${limit}`)),

  notifications: (limit = 30) => request<Page<NotificationItem> & { unread: number; staff_unread?: number }>(v1(`/notifications?limit=${limit}`)),
  readNotification: (id: number) => request<NotificationItem>(v1(`/notifications/${id}/read`), { method: 'POST' }),
  readAllNotifications: () => request<{ marked: number }>(v1('/notifications/read-all'), { method: 'POST' }),
};
