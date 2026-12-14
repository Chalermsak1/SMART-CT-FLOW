// ═════════════════════════════════════════════════════════════════════════════
// Smart CT Flow — Simulation Engine
// -----------------------------------------------------------------------------
// Every constant, formula, synthetic-data generator, scheduler and KPI used by
// the application lives in this file. Nothing here talks to a server, a real
// hospital system, a GPS provider or a traffic API: all data is SYNTHETIC and
// generated deterministically from a numeric seed.
//
// Time unit: simulated hospital minutes since 00:00 (e.g. 480 = 08:00).
// ═════════════════════════════════════════════════════════════════════════════

import type {
  AmbulanceState,
  ArrivalPrediction,
  BottleneckMetric,
  CTMachine,
  CTProtocol,
  CTReadyPrediction,
  Cohort,
  ComparisonResult,
  ElectiveProtocolId,
  EmergencyCase,
  EmergencyType,
  InjectedEmergency,
  Insight,
  IntrinsicDurations,
  KpiDelta,
  MachineId,
  MachineSegment,
  Mobility,
  OperationalStage,
  Patient,
  PatientClass,
  PatientRecord,
  Point,
  PredictionBreakdown,
  PredictionInput,
  PrepSegment,
  ProtocolId,
  QueueEntry,
  ReservationWindow,
  ScenarioId,
  ScenarioKpis,
  SchedulePlan,
  SimEvent,
  SimulationConfig,
  SimulationResult,
  StageId,
  TrafficEvent,
  TransferCase,
  TransferOutcome,
  TransferStatus,
} from '../types';

// ─────────────────────────────────────────────────────────────────────────────
// 1. Operational constants
// ─────────────────────────────────────────────────────────────────────────────

export const DAY_START = 8 * 60; // CT rooms open 08:00
export const SERVICE_WINDOW_END = 19 * 60; // standard service window ends 19:00
export const SERVICE_WINDOW_HOURS = (SERVICE_WINDOW_END - DAY_START) / 60; // 11 h
export const TIMELINE_START = 8 * 60;
export const TIMELINE_END = 20 * 60;
export const FIXED_SLOT_MIN = 15;
export const PREP_BAY_COUNT = 3;
export const BAY_OVERHEAD_MIN = 1;
export const APPROVAL_LATENCY_MIN = 1; // modelled Chief Radiographer approval time
export const EMERGENCY_BUFFER_MIN = 12;
export const LANE_TOLERANCE_MIN = 6;
export const SMART_SLOT_SLACK = 1.08; // planned slot = predicted occupancy × slack (absorbs variance)
export const TRANSFER_HANDOVER_SYNC_MIN = 3;
export const TRANSFER_REQUEST_LEAD_MIN = 25;
export const TRANSFER_NOTIFY_LEAD_MIN = 20;
export const AMBULANCE_SPEED_KM_PER_MIN = 0.85; // ≈ 51 km/h average
export const TRAFFIC_EXPECTED_MIN_PER_KM = 0.06; // historical average congestion
export const CONGESTION_STRETCH = 0.07; // fraction of route affected per traffic event
export const DEFAULT_SEED = 9520;
export const LIVE_TARGET_START = 13 * 60 + 30;

export const DEFAULT_CONFIG: SimulationConfig = {
  dailyPatients: 95,
  prepBay: true,
  laneSplitting: true,
  etaSync: true,
  emergencyPerDay: 4,
  seed: DEFAULT_SEED,
};

export const MACHINE_IDS: MachineId[] = ['CT-1', 'CT-2'];

export const MACHINES: Record<MachineId, CTMachine> = {
  'CT-1': {
    id: 'CT-1',
    name: 'CT-1',
    lane: 'Fast-Track / Non-Contrast',
    thaiLane: 'ช่องทางด่วน · ไม่ฉีดสารทึบรังสี',
    description: 'Brain non-contrast and ambulatory OPD. Accepts eligible overflow from CT-2.',
    acceptsOverflowFrom: 'CT-2',
  },
  'CT-2': {
    id: 'CT-2',
    name: 'CT-2',
    lane: 'Complex / Contrast',
    thaiLane: 'เคสซับซ้อน · ฉีดสารทึบรังสี',
    description: 'Chest, abdomen, CTA, IPD and ICU. Accepts overflow from CT-1.',
    acceptsOverflowFrom: 'CT-1',
  },
};

export const PROTOCOLS: Record<ProtocolId, CTProtocol> = {
  brain: { id: 'brain', name: 'CT Brain', shortName: 'Brain', baseScanMin: 2.5, contrastRate: 0.1, mixWeight: 0.42, bodyRegion: false },
  chest: { id: 'chest', name: 'CT Chest', shortName: 'Chest', baseScanMin: 3.5, contrastRate: 0.4, mixWeight: 0.27, bodyRegion: true },
  abdomen: { id: 'abdomen', name: 'CT Abdomen', shortName: 'Abdomen', baseScanMin: 5, contrastRate: 0.75, mixWeight: 0.22, bodyRegion: true },
  cta: { id: 'cta', name: 'CT Angiography', shortName: 'CTA', baseScanMin: 6, contrastRate: 1, mixWeight: 0.09, bodyRegion: true },
  stroke: { id: 'stroke', name: 'Stroke CT (NCCT + CTA)', shortName: 'Stroke', baseScanMin: 6, contrastRate: 1, mixWeight: 0, bodyRegion: false, emergencyOnly: true },
  trauma: { id: 'trauma', name: 'Trauma Pan-Scan', shortName: 'Trauma', baseScanMin: 9, contrastRate: 1, mixWeight: 0, bodyRegion: true, emergencyOnly: true },
};

export const ELECTIVE_PROTOCOLS: ElectiveProtocolId[] = ['brain', 'chest', 'abdomen', 'cta'];

export const STAGES: OperationalStage[] = [
  { id: 'prescan', label: 'Pre-scan / IV / Lab', thaiLabel: 'คัดกรอง / ตรวจไต', short: 'Pre-scan Check', targetMin: 10, description: 'Check-in, safety screening and eGFR lab when required.' },
  { id: 'prep', label: 'Prep Bay', thaiLabel: 'เตรียมผู้ป่วย', short: 'Prep Bay', targetMin: 12, description: 'Changing, metal removal and IV cannulation outside the CT room.' },
  { id: 'positioning', label: 'Room In & Positioning', thaiLabel: 'เข้าห้อง / จัดท่า', short: 'Room In & Positioning', targetMin: 5, description: 'Transfer to table, in-room IV (if no prep bay), injector set-up.' },
  { id: 'scan', label: 'Actual Scan', thaiLabel: 'สแกน', short: 'Scan', targetMin: 7, description: 'CT acquisition (table time).' },
  { id: 'turnover', label: 'Room Turnover', thaiLabel: 'เตรียมห้องถัดไป', short: 'Turnover', targetMin: 5, description: 'Patient exit and cleaning; enhanced clean after isolation.' },
];

/**
 * Explainable additive duration model (minutes). These coefficients drive BOTH
 * the synthetic cohort (as distribution means) and the Service-Time Predictor.
 */
export const DURATION_MODEL = {
  checkIn: 4,
  lab: 16, // point-of-care eGFR turnaround
  gown: { head: 1.5, body: 3.5 },
  metalExtra: 1.5,
  inRoomIV: 6, // IV cannulation by the CT team inside the room
  positioning: { ambulatory: 1.5, wheelchair: 2.6, stretcher: 4, icu: 9 } as Record<Mobility, number>,
  isolationPositioning: 3, // PPE donning, isolation precautions
  isolationTurnover: 8, // enhanced terminal cleaning
  contrastSetup: 2, // injector connection, test bolus, post-injection check
  turnover: 2.5,
  transferRegistrationManual: 12, // phone + paperwork reconciliation without ETA sync
  emergency: {
    triage: 12, // ED triage + physician order + CT notification (no pre-alert pathway)
    transportTraditional: 4,
    directToCT: 1, // pre-alerted direct-to-CT pathway
    walkInAlert: 2,
    positioning: 1.5,
    unbriefedTeamExtra: 1.5, // team not pre-briefed (traditional)
    turnover: { 'Code Stroke': 3.5, Trauma: 6 } as Record<EmergencyType, number>,
  },
};

const PATIENT_MIX = {
  transferShare: 0.05,
  icuShare: 0.07,
  ipdShare: 0.25,
  isolation: { OPD: 0.02, IPD: 0.1, ICU: 0.15, Transfer: 0.1, Emergency: 0 } as Record<PatientClass, number>,
  existingLine: { OPD: 0, IPD: 0.55, ICU: 1, Transfer: 0.75, Emergency: 1 } as Record<PatientClass, number>,
};

export const STAGE_BOTTLENECK_LABEL: Record<StageId | 'queue', string> = {
  prescan: 'Pre-scan / eGFR Lab',
  prep: 'Prep Bay / IV Delay',
  positioning: 'Positioning / In-room IV',
  scan: 'Scan Duration',
  turnover: 'Room Turnover',
  queue: 'Queue Waiting',
};

// ─────────────────────────────────────────────────────────────────────────────
// 2. Synthetic geography (abstract map, NOT real GPS)
// ─────────────────────────────────────────────────────────────────────────────

export const MAP_VIEWBOX = { width: 100, height: 64 };

export const RECEIVING_HOSPITAL = {
  code: 'RX',
  name: 'Smart CT Center (Receiving)',
  point: { x: 88, y: 30 } as Point,
};

export const REFERRING_HOSPITALS = [
  { code: 'RH-A', name: 'Community Hospital A', km: 22, point: { x: 12, y: 12 } },
  { code: 'RH-B', name: 'District Hospital B', km: 38, point: { x: 7, y: 44 } },
  { code: 'RH-C', name: 'District Hospital C', km: 54, point: { x: 30, y: 57 } },
  { code: 'RH-D', name: 'Provincial Hospital D', km: 68, point: { x: 26, y: 6 } },
  { code: 'RH-E', name: 'Community Hospital E', km: 30, point: { x: 46, y: 8 } },
  { code: 'RH-F', name: 'District Hospital F', km: 45, point: { x: 52, y: 58 } },
];

const TRAFFIC_LABELS = [
  'Congestion on ring road',
  'Road works — single lane',
  'Collision ahead — slow traffic',
  'School-zone peak traffic',
  'Market-day congestion',
];

// ─────────────────────────────────────────────────────────────────────────────
// 3. Deterministic random numbers & small math helpers
// ─────────────────────────────────────────────────────────────────────────────

export interface Rng {
  next(): number;
  normal(): number;
  lognormal(sigma: number): number;
  range(a: number, b: number): number;
  weighted<T>(items: [T, number][]): T;
}

export function createRng(seed: number): Rng {
  let s = (seed >>> 0) || 1;
  const next = () => {
    s = (s + 0x6d2b79f5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  let spare: number | null = null;
  const normal = () => {
    if (spare !== null) {
      const v = spare;
      spare = null;
      return v;
    }
    let u = 0;
    while (u === 0) u = next();
    const v = next();
    const mag = Math.sqrt(-2 * Math.log(u));
    spare = mag * Math.sin(2 * Math.PI * v);
    return mag * Math.cos(2 * Math.PI * v);
  };
  return {
    next,
    normal,
    // mean-one log-normal multiplier
    lognormal: (sigma: number) => Math.exp(sigma * normal() - (sigma * sigma) / 2),
    range: (a: number, b: number) => a + (b - a) * next(),
    weighted<T>(items: [T, number][]): T {
      const total = items.reduce((acc, [, w]) => acc + w, 0);
      let r = next() * total;
      for (const [v, w] of items) {
        r -= w;
        if (r <= 0) return v;
      }
      return items[items.length - 1][0];
    },
  };
}

export const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
export const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : 0);
export function percentile(xs: number[], p: number): number {
  if (!xs.length) return 0;
  const s = [...xs].sort((a, b) => a - b);
  const idx = clamp((s.length - 1) * p, 0, s.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return s[lo] + (s[hi] - s[lo]) * (idx - lo);
}
export const median = (xs: number[]) => percentile(xs, 0.5);

function shuffle<T>(arr: T[], rng: Rng): T[] {
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(rng.next() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  return arr;
}

function fnv1a(str: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(16).toUpperCase().padStart(8, '0');
}

const ID_CHARS = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ';
function anonId(prefix: string, rng: Rng, used: Set<string>): string {
  for (;;) {
    let code = '';
    for (let i = 0; i < 4; i++) code += ID_CHARS[Math.floor(rng.next() * ID_CHARS.length)];
    const id = `${prefix}-${code}`;
    if (!used.has(id)) {
      used.add(id);
      return id;
    }
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// 4. Synthetic cohort generation
// ─────────────────────────────────────────────────────────────────────────────

function homeLane(contrast: boolean, mobility: Mobility, protocol: ProtocolId, ct1Eligible: boolean): MachineId {
  return !contrast && ct1Eligible && (mobility === 'ambulatory' || protocol === 'brain') ? 'CT-1' : 'CT-2';
}

function buildPatient(cls: PatientClass, seq: number, rng: Rng, used: Set<string>): Patient {
  const M = DURATION_MODEL;
  const protocol: ElectiveProtocolId =
    cls === 'Transfer'
      ? rng.weighted<ElectiveProtocolId>([['cta', 0.4], ['brain', 0.3], ['abdomen', 0.3]])
      : cls === 'ICU'
        ? rng.weighted<ElectiveProtocolId>([['brain', 0.45], ['chest', 0.35], ['abdomen', 0.2]])
        : rng.weighted<ElectiveProtocolId>(ELECTIVE_PROTOCOLS.map((p) => [p, PROTOCOLS[p].mixWeight]));
  const proto = PROTOCOLS[protocol];
  const contrast = rng.next() < proto.contrastRate;
  const mobRoll = rng.next();
  const mobility: Mobility =
    cls === 'ICU' ? 'icu' : cls === 'Transfer' ? 'stretcher' : cls === 'IPD' ? (mobRoll < 0.7 ? 'stretcher' : 'ambulatory') : mobRoll < 0.08 ? 'stretcher' : 'ambulatory';
  const isolation = rng.next() < PATIENT_MIX.isolation[cls];
  const age = Math.round(clamp(58 + 15 * rng.normal(), 18, 94));
  const existingLine = rng.next() < PATIENT_MIX.existingLine[cls];
  const needsIV = contrast && !existingLine;
  const riskRoll = rng.next();
  const recentRoll = rng.next();
  const needsEGFR = contrast && (cls === 'Transfer' || ((age >= 65 || riskRoll < 0.2) && recentRoll < 0.65));
  const egfrRaw = Math.round(clamp(92 - Math.max(0, age - 40) * 0.7 + 12 * rng.normal(), 36, 125));
  const metalRemoval = rng.next() < (proto.bodyRegion ? 0.4 : 0.2);
  const ct1Eligible = mobility !== 'icu' && !isolation;

  // Draw every stochastic component unconditionally so the RNG stream stays aligned.
  const d = {
    checkIn: M.checkIn * rng.lognormal(0.25),
    registrationManual: M.transferRegistrationManual * rng.lognormal(0.3),
    lab: M.lab * rng.lognormal(0.3),
    gown: ((proto.bodyRegion ? M.gown.body : M.gown.head) + (metalRemoval ? M.metalExtra : 0)) * rng.lognormal(0.3),
    iv: M.inRoomIV * rng.lognormal(0.35),
    ivDifficult: rng.next() < 0.1 ? 4 + 6 * rng.next() : 0,
    positioning: (M.positioning[mobility] + (isolation ? M.isolationPositioning : 0)) * rng.lognormal(0.25),
    contrastSetup: M.contrastSetup * rng.lognormal(0.2),
    scan: proto.baseScanMin * rng.lognormal(0.15),
    turnover: M.turnover * rng.lognormal(0.2) + (isolation ? M.isolationTurnover * rng.lognormal(0.15) : 0),
    punct: rng.normal(),
  };
  const punctuality =
    cls === 'OPD' ? clamp(7 * d.punct, -20, 25) : cls === 'IPD' ? clamp(5 + 9 * d.punct, -8, 35) : cls === 'ICU' ? clamp(3 + 6 * d.punct, -5, 25) : 0;

  const durations: IntrinsicDurations = {
    checkIn: d.checkIn,
    registrationManual: cls === 'Transfer' ? d.registrationManual : 0,
    lab: needsEGFR ? d.lab : 0,
    gown: cls === 'Transfer' ? 0 : d.gown,
    iv: needsIV ? d.iv + d.ivDifficult : 0,
    positioning: d.positioning,
    contrastSetup: contrast ? d.contrastSetup : 0,
    scan: d.scan,
    turnover: d.turnover,
  };

  return {
    id: anonId('PX', rng, used),
    seq,
    patientClass: cls,
    protocol,
    contrast,
    mobility,
    isolation,
    age,
    existingLine,
    needsIV,
    needsEGFR,
    egfr: contrast ? egfrRaw : null,
    metalRemoval,
    lane: homeLane(contrast, mobility, protocol, ct1Eligible),
    ct1Eligible,
    bookingOrder: seq,
    punctuality,
    durations,
  };
}

/** Generates the scheduled cohort (OPD, IPD, ICU and inter-hospital transfers). */
export function generateSyntheticPatients(count: number, seed: number): Patient[] {
  const rng = createRng(seed * 7919 + 17);
  const nTransfer = Math.max(2, Math.round(count * PATIENT_MIX.transferShare));
  const nICU = Math.round(count * PATIENT_MIX.icuShare);
  const nIPD = Math.round(count * PATIENT_MIX.ipdShare);
  const nOPD = count - nTransfer - nICU - nIPD;
  const classes: PatientClass[] = [
    ...Array<PatientClass>(nOPD).fill('OPD'),
    ...Array<PatientClass>(nIPD).fill('IPD'),
    ...Array<PatientClass>(nICU).fill('ICU'),
    ...Array<PatientClass>(nTransfer).fill('Transfer'),
  ];
  shuffle(classes, rng);
  const used = new Set<string>();
  return classes.map((cls, i) => buildPatient(cls, i, rng, used));
}

function buildEmergencyPatient(type: EmergencyType, seq: number, rng: Rng, used: Set<string>, prefix = 'EX'): Patient {
  const M = DURATION_MODEL.emergency;
  const protocol: ProtocolId = type === 'Code Stroke' ? 'stroke' : 'trauma';
  const triage = DURATION_MODEL.emergency.triage * rng.lognormal(0.25);
  const positioning = M.positioning * rng.lognormal(0.2);
  const contrastSetup = 0.5 * rng.lognormal(0.2); // injector pre-loaded
  const scan = PROTOCOLS[protocol].baseScanMin * rng.lognormal(0.12);
  const turnover = M.turnover[type] * rng.lognormal(0.2);
  const age = Math.round(clamp((type === 'Code Stroke' ? 70 : 42) + 13 * rng.normal(), 18, 95));
  return {
    id: anonId(prefix, rng, used),
    seq,
    patientClass: 'Emergency',
    protocol,
    contrast: true,
    mobility: 'stretcher',
    isolation: false,
    age,
    existingLine: true,
    needsIV: false,
    needsEGFR: false, // waived under emergency stroke / trauma protocol
    egfr: null,
    metalRemoval: false,
    lane: type === 'Code Stroke' ? 'CT-1' : 'CT-2',
    ct1Eligible: true,
    bookingOrder: 10_000 + seq,
    punctuality: 0,
    durations: {
      checkIn: triage,
      registrationManual: 0,
      lab: 0,
      gown: 0,
      iv: 0,
      positioning,
      contrastSetup,
      scan,
      turnover,
    },
  };
}

/** Unscheduled emergencies (Code Stroke / Trauma). Same events feed both scenarios. */
export function generateEmergencyEvents(
  count: number,
  seed: number,
  window: { from: number; to: number } = { from: DAY_START + 30, to: 17 * 60 + 30 },
): { emergencies: EmergencyCase[]; patients: Patient[] } {
  const rng = createRng(seed * 104729 + 3);
  const used = new Set<string>();
  const emergencies: EmergencyCase[] = [];
  const patients: Patient[] = [];
  const span = Math.max(30, window.to - window.from);
  for (let k = 0; k < count; k++) {
    const arrivalTime = Math.round(window.from + ((k + 0.15 + 0.7 * rng.next()) * span) / Math.max(1, count));
    const type: EmergencyType = rng.next() < 0.55 ? 'Code Stroke' : 'Trauma';
    const preAlertLeadMin = rng.next() < 0.7 ? Math.round(8 + 12 * rng.next()) : 0;
    const patient = buildEmergencyPatient(type, k, rng, used);
    const id = `ER-${String(k + 1).padStart(2, '0')}`;
    patient.emergencyId = id;
    emergencies.push({ id, patientId: patient.id, type, arrivalTime, preAlertLeadMin, knownAt: arrivalTime - preAlertLeadMin, injected: false });
    patients.push(patient);
  }
  return { emergencies, patients };
}

function buildRoute(a: Point, b: Point, rng: Rng): Point[] {
  const pts: Point[] = [a];
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const nx = -dy / len;
  const ny = dx / len;
  for (const f of [0.28, 0.55, 0.8]) {
    const off = (rng.next() - 0.5) * 12;
    pts.push({ x: a.x + dx * f + nx * off, y: a.y + dy * f + ny * off });
  }
  pts.push(b);
  return pts;
}

const TRANSFER_DIAGNOSES: Record<ElectiveProtocolId, string[]> = {
  cta: ['Suspected aortic dissection', 'Suspected pulmonary embolism', 'Large-vessel occlusion work-up'],
  brain: ['Head injury — GCS 13, on anticoagulant', 'Subdural haematoma follow-up', 'Acute confusion — rule out bleed'],
  abdomen: ['Acute abdomen — suspected perforation', 'Suspected appendiceal abscess', 'Blunt abdominal injury — stable'],
  chest: ['Chest trauma — stable', 'Suspected empyema'],
};

/** Inter-hospital transfers: departure time, synthetic route and traffic events. */
export function generateTransferCases(patients: Patient[], seed: number): TransferCase[] {
  const rng = createRng(seed * 31337 + 11);
  const tps = patients.filter((p) => p.patientClass === 'Transfer');
  const hospitals = shuffle([...REFERRING_HOSPITALS], rng);
  const from = 8 * 60 + 30;
  const to = 15 * 60 + 30;
  const n = Math.max(1, tps.length);
  return tps.map((p, k) => {
    const h = hospitals[k % hospitals.length];
    const distanceKm = Math.round(h.km * (0.92 + 0.16 * rng.next()) * 10) / 10;
    const departureTime = Math.round(from + ((k + 0.2 + 0.6 * rng.next()) * (to - from)) / n);
    const nEvents = (rng.next() < 0.7 ? 1 : 0) + (rng.next() < 0.3 ? 1 : 0);
    const trafficEvents: TrafficEvent[] = [];
    for (let e = 0; e < nEvents; e++) {
      trafficEvents.push({
        atProgress: 0.15 + 0.6 * rng.next(),
        delayMin: Math.round((3 + 10 * rng.next()) * 10) / 10,
        label: TRAFFIC_LABELS[Math.floor(rng.next() * TRAFFIC_LABELS.length)],
      });
    }
    trafficEvents.sort((a, b) => a.atProgress - b.atProgress);
    for (let e = 1; e < trafficEvents.length; e++) {
      trafficEvents[e].atProgress = Math.min(0.88, Math.max(trafficEvents[e].atProgress, trafficEvents[e - 1].atProgress + CONGESTION_STRETCH + 0.05));
    }
    const route = buildRoute(h.point, RECEIVING_HOSPITAL.point, rng);
    const diagList = TRANSFER_DIAGNOSES[p.protocol as ElectiveProtocolId] ?? TRANSFER_DIAGNOSES.cta;
    const diagnosis = diagList[Math.floor(rng.next() * diagList.length)];
    const allergyRoll = rng.next();
    const sbp = Math.round(118 + 24 * rng.next());
    const hr = Math.round(72 + 30 * rng.next());
    const spo2 = Math.round(94 + 5 * rng.next());
    const weightKg = Math.round(50 + 40 * rng.next());
    const tc: TransferCase = {
      id: `TR-${String(k + 1).padStart(2, '0')}`,
      patientId: p.id,
      sourceHospital: h.name,
      sourceCode: h.code,
      distanceKm,
      departureTime,
      requestTime: departureTime - TRANSFER_REQUEST_LEAD_MIN,
      baseSpeedKmPerMin: AMBULANCE_SPEED_KM_PER_MIN,
      trafficEvents,
      route,
      priority: p.protocol === 'cta' ? 'Urgent' : 'Semi-urgent',
      diagnosis,
      clinical: {
        egfr: p.egfr,
        ivInSitu: p.existingLine ? '20G line in situ' : p.contrast ? 'IV required before contrast' : 'Not required',
        allergy: allergyRoll < 0.9 ? 'No known contrast allergy' : 'Prior mild contrast reaction — premedicated',
        vitals: `BP ${sbp}/${Math.round(sbp * 0.62)} · HR ${hr} · SpO₂ ${spo2}%`,
        weightKg,
        priorImaging: 'Referral report attached (synthetic)',
      },
      actualArrival: 0,
    };
    tc.actualArrival = departureTime + travelTime(tc);
    p.transferId = tc.id;
    return tc;
  });
}

function cohortFingerprint(patients: Patient[], emergencies: EmergencyCase[], transfers: TransferCase[]): string {
  const r = (v: number) => Math.round(v * 100);
  const sig = [
    patients.map((p) => [p.id, p.patientClass, p.protocol, +p.contrast, p.mobility, r(p.punctuality), ...Object.values(p.durations).map(r)].join(':')).join('|'),
    emergencies.map((e) => [e.id, e.type, r(e.arrivalTime), e.preAlertLeadMin].join(':')).join('|'),
    transfers.map((t) => [t.id, r(t.departureTime), r(t.distanceKm), r(t.actualArrival)].join(':')).join('|'),
  ].join('#');
  return fnv1a(sig);
}

export function generateCohort(config: SimulationConfig, emergencyWindow?: { from: number; to: number }): Cohort {
  const scheduled = generateSyntheticPatients(config.dailyPatients, config.seed);
  const transfers = generateTransferCases(scheduled, config.seed);
  const { emergencies, patients: emPatients } = generateEmergencyEvents(config.emergencyPerDay, config.seed, emergencyWindow);
  const patients = [...scheduled, ...emPatients];
  return { seed: config.seed, patients, emergencies, transfers, fingerprint: cohortFingerprint(patients, emergencies, transfers) };
}

// ─────────────────────────────────────────────────────────────────────────────
// 5. Ambulance movement & ETA prediction (simulated — no GPS / traffic APIs)
// ─────────────────────────────────────────────────────────────────────────────

interface TravelSegment {
  p0: number;
  p1: number;
  dur: number;
  congested: boolean;
  event?: TrafficEvent;
}

function travelSegments(tr: TransferCase): TravelSegment[] {
  const D = tr.distanceKm;
  const v = tr.baseSpeedKmPerMin;
  const segs: TravelSegment[] = [];
  let cursor = 0;
  for (const ev of tr.trafficEvents) {
    const start = Math.max(ev.atProgress, cursor);
    const end = Math.min(1, start + CONGESTION_STRETCH);
    if (start > cursor) segs.push({ p0: cursor, p1: start, dur: ((start - cursor) * D) / v, congested: false });
    segs.push({ p0: start, p1: end, dur: ((end - start) * D) / v + ev.delayMin, congested: true, event: ev });
    cursor = end;
  }
  if (cursor < 1) segs.push({ p0: cursor, p1: 1, dur: ((1 - cursor) * D) / v, congested: false });
  return segs;
}

export function travelTime(tr: TransferCase): number {
  return travelSegments(tr).reduce((a, s) => a + s.dur, 0);
}

interface RouteLocation {
  progress: number;
  segment: TravelSegment | null;
  segFrac: number;
  delayAccrued: number;
}

function locate(tr: TransferCase, t: number): RouteLocation {
  const elapsed = t - tr.departureTime;
  if (elapsed <= 0) return { progress: 0, segment: null, segFrac: 0, delayAccrued: 0 };
  let acc = 0;
  let delay = 0;
  for (const s of travelSegments(tr)) {
    if (elapsed <= acc + s.dur) {
      const f = (elapsed - acc) / s.dur;
      if (s.congested && s.event) delay += f * s.event.delayMin;
      return { progress: s.p0 + (s.p1 - s.p0) * f, segment: s, segFrac: f, delayAccrued: delay };
    }
    acc += s.dur;
    if (s.congested && s.event) delay += s.event.delayMin;
  }
  return { progress: 1, segment: null, segFrac: 1, delayAccrued: delay };
}

export function pointOnRoute(route: Point[], progress: number): Point {
  const lens: number[] = [];
  let total = 0;
  for (let i = 1; i < route.length; i++) {
    const l = Math.hypot(route[i].x - route[i - 1].x, route[i].y - route[i - 1].y);
    lens.push(l);
    total += l;
  }
  let target = clamp(progress, 0, 1) * total;
  for (let i = 0; i < lens.length; i++) {
    if (target <= lens[i] || i === lens.length - 1) {
      const f = lens[i] ? clamp(target / lens[i], 0, 1) : 0;
      return { x: route[i].x + (route[i + 1].x - route[i].x) * f, y: route[i].y + (route[i + 1].y - route[i].y) * f };
    }
    target -= lens[i];
  }
  return route[route.length - 1];
}

/**
 * Predicts hospital arrival using ONLY information observable at time `t`:
 * scheduled departure, simulated position, current speed in a congested stretch
 * and a historical traffic allowance for the remaining distance.
 */
export function predictPatientArrival(tr: TransferCase, t: number): ArrivalPrediction {
  const D = tr.distanceKm;
  const v = tr.baseSpeedKmPerMin;
  if (t < tr.departureTime) {
    const eta = tr.departureTime + D / v + TRAFFIC_EXPECTED_MIN_PER_KM * D;
    const u = 3 + 0.12 * D;
    return { eta, lower: eta - 0.45 * u, upper: eta + u, uncertainty: u, basis: 'Planned departure + historical traffic' };
  }
  if (t >= tr.actualArrival) {
    return { eta: tr.actualArrival, lower: tr.actualArrival, upper: tr.actualArrival, uncertainty: 0, basis: 'Arrived' };
  }
  const loc = locate(tr, t);
  let remaining = 0;
  let afterKm: number;
  if (loc.segment && loc.segment.congested) {
    // observed slow speed persists over the remaining congested stretch
    remaining += (1 - loc.segFrac) * loc.segment.dur;
    afterKm = (1 - loc.segment.p1) * D;
  } else {
    afterKm = (1 - loc.progress) * D;
  }
  remaining += afterKm / v + TRAFFIC_EXPECTED_MIN_PER_KM * afterKm;
  const remainingKm = (1 - loc.progress) * D;
  const u = 1 + 0.1 * remainingKm + (loc.segment?.congested ? 2.5 : 0);
  const eta = t + remaining;
  return {
    eta,
    lower: Math.max(t, eta - 0.45 * u),
    upper: eta + u,
    uncertainty: u,
    basis: loc.segment?.congested ? 'Live position + observed congestion speed' : 'Live position + historical traffic',
  };
}

/** CT-ready = predicted arrival + handover/preparation needed after arrival. */
export function predictCTReadyTime(tr: TransferCase, t: number, etaSync: boolean, patient?: Patient): CTReadyPrediction {
  const a = predictPatientArrival(tr, t);
  const M = DURATION_MODEL;
  const handover = etaSync
    ? TRANSFER_HANDOVER_SYNC_MIN
    : M.checkIn + M.transferRegistrationManual + (patient?.contrast ? M.lab : 0);
  return {
    ctReady: a.eta + handover,
    lower: a.lower + handover * 0.85,
    upper: a.upper + handover * 1.3,
    handoverMin: handover,
    basis: etaSync
      ? 'Pre-registered · eGFR & IV verified before departure'
      : 'Manual registration + repeat eGFR on arrival',
  };
}

export function computeAmbulanceState(tr: TransferCase, t: number, record?: PatientRecord): AmbulanceState {
  const prediction = predictPatientArrival(tr, t);
  const loc = locate(tr, t);
  let status: TransferStatus;
  if (t < tr.departureTime) status = 'Awaiting Departure';
  else if (t < tr.actualArrival) status = loc.segment?.congested ? 'Traffic Delay' : prediction.eta - t <= 5 ? 'Arriving' : 'En Route';
  else if (!record || t < record.roomIn) status = 'Arrived';
  else if (t < record.turnoverEnd) status = 'In CT';
  else status = 'Completed';
  const seg = loc.segment;
  const speedKmh =
    t < tr.departureTime || t >= tr.actualArrival || !seg
      ? 0
      : (((seg.p1 - seg.p0) * tr.distanceKm) / seg.dur) * 60;
  return {
    transferId: tr.id,
    status,
    progress: t >= tr.actualArrival ? 1 : loc.progress,
    position: pointOnRoute(tr.route, t >= tr.actualArrival ? 1 : loc.progress),
    remainingKm: Math.max(0, (1 - (t >= tr.actualArrival ? 1 : loc.progress)) * tr.distanceKm),
    speedKmh,
    inTraffic: t < tr.actualArrival && !!seg?.congested,
    delayAccruedMin: loc.delayAccrued,
    prediction,
  };
}

/** Times at which each congestion stretch begins (for ETA-revision notifications). */
export function trafficEventTimes(tr: TransferCase): { time: number; event: TrafficEvent }[] {
  const out: { time: number; event: TrafficEvent }[] = [];
  let acc = tr.departureTime;
  for (const s of travelSegments(tr)) {
    if (s.congested && s.event) out.push({ time: acc, event: s.event });
    acc += s.dur;
  }
  return out;
}

// ─────────────────────────────────────────────────────────────────────────────
// 6. Service-time prediction (explainable additive model)
// ─────────────────────────────────────────────────────────────────────────────

export function predictRoomDuration(input: PredictionInput): PredictionBreakdown {
  const M = DURATION_MODEL;
  const proto = PROTOCOLS[input.protocol];
  const positioningBase = M.positioning.ambulatory;
  const mobilityImpact = M.positioning[input.mobility] - M.positioning.ambulatory;
  const inRoomIV = input.contrast && !input.prepBay ? M.inRoomIV : 0;
  const contrastImpact = input.contrast ? M.contrastSetup + inRoomIV : 0;
  const isolationImpact = input.isolation ? M.isolationPositioning + M.isolationTurnover : 0;
  const scan = proto.baseScanMin;
  const turnover = M.turnover;
  const total = positioningBase + mobilityImpact + contrastImpact + isolationImpact + scan + turnover;
  const items = [
    { key: 'base', label: 'Base protocol scan', minutes: scan, note: `${proto.name} table time incl. scouts` },
    { key: 'positioning', label: 'Room-in & positioning', minutes: positioningBase, note: 'Walk-in transfer to table' },
    { key: 'mobility', label: 'Mobility assistance', minutes: mobilityImpact, note: input.mobility === 'icu' ? 'Monitors, lines, ventilator, ICU team' : input.mobility === 'stretcher' ? 'Slide-board stretcher transfer' : 'No assistance needed' },
    { key: 'contrast', label: 'Contrast preparation', minutes: contrastImpact, note: !input.contrast ? 'Non-contrast study' : inRoomIV ? 'Injector set-up + IV cannulation in room' : 'Injector set-up (IV placed in Prep Bay)' },
    { key: 'isolation', label: 'Isolation precautions', minutes: isolationImpact, note: input.isolation ? 'PPE donning + enhanced terminal clean' : 'Standard precautions' },
    { key: 'turnover', label: 'Room turnover', minutes: turnover, note: 'Patient exit + surface clean' },
  ];
  return {
    input,
    items,
    baseProtocolMin: scan,
    contrastImpactMin: contrastImpact,
    mobilityImpactMin: mobilityImpact,
    isolationImpactMin: isolationImpact,
    positioningMin: positioningBase,
    turnoverMin: turnover,
    inRoomIVMin: inRoomIV,
    scanOnlyMin: scan,
    totalRoomMin: total,
    fixedSlotMin: FIXED_SLOT_MIN,
    deltaVsSlot: total - FIXED_SLOT_MIN,
    // empirical P10–P90 band from the log-normal noise used in the synthetic cohort
    rangeLow: total * 0.8,
    rangeHigh: total * 1.24,
  };
}

/** Expected room occupancy for a specific patient (scheduler / dispatcher view). */
export function expectedOccupancy(p: Patient, ivInRoom: boolean): number {
  const M = DURATION_MODEL;
  if (p.patientClass === 'Emergency') {
    const type: EmergencyType = p.protocol === 'stroke' ? 'Code Stroke' : 'Trauma';
    return M.emergency.positioning + 0.5 + PROTOCOLS[p.protocol].baseScanMin + M.emergency.turnover[type];
  }
  return (
    M.positioning[p.mobility] +
    (p.isolation ? M.isolationPositioning + M.isolationTurnover : 0) +
    (p.contrast ? M.contrastSetup : 0) +
    (ivInRoom && p.needsIV ? M.inRoomIV : 0) +
    PROTOCOLS[p.protocol].baseScanMin +
    M.turnover
  );
}

function predictedPreLead(p: Patient, useBay: boolean): number {
  const M = DURATION_MODEL;
  return (
    M.checkIn +
    (p.needsEGFR ? M.lab : 0) +
    (PROTOCOLS[p.protocol].bodyRegion ? M.gown.body : M.gown.head) +
    (p.metalRemoval ? M.metalExtra : 0) +
    (p.needsIV && useBay ? M.inRoomIV + BAY_OVERHEAD_MIN + 2 : 0)
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// 7. Scheduling policies
// ─────────────────────────────────────────────────────────────────────────────

/** Scenario A: fixed 15-minute slots, static lane assignment, manual transfers. */
export function schedulePatientsTraditional(cohort: Cohort): SchedulePlan {
  const counters: Record<MachineId, number> = { 'CT-1': 0, 'CT-2': 0 };
  const entries: QueueEntry[] = [];
  const scheduled = cohort.patients
    .filter((p) => p.patientClass !== 'Emergency' && p.patientClass !== 'Transfer')
    .sort((a, b) => a.bookingOrder - b.bookingOrder);
  for (const p of scheduled) {
    const m = p.lane;
    const appointment = DAY_START + counters[m]++ * FIXED_SLOT_MIN;
    entries.push({
      patientId: p.id,
      kind: 'scheduled',
      plannedMachine: m,
      appointment,
      instructedArrival: appointment - (p.patientClass === 'OPD' ? 30 : 15),
      plannedDuration: FIXED_SLOT_MIN,
    });
  }
  for (const p of cohort.patients.filter((x) => x.patientClass === 'Transfer')) {
    entries.push({ patientId: p.id, kind: 'transfer', plannedMachine: p.lane, appointment: null, instructedArrival: null, plannedDuration: FIXED_SLOT_MIN });
  }
  return { entries, buffers: [] };
}

interface Interval {
  start: number;
  end: number;
}

function firstFit(intervals: Interval[], earliest: number, dur: number): number {
  let t = earliest;
  const sorted = [...intervals].sort((a, b) => a.start - b.start);
  for (const iv of sorted) {
    if (iv.end <= t) continue;
    if (iv.start >= t + dur) break;
    t = Math.max(t, iv.end);
  }
  return t;
}

/**
 * Scenario B: variable service-time slots packed first-fit from predicted room
 * occupancy, lane balancing (when lane splitting is on), emergency buffers and
 * transfer auto-buffers at the predicted CT-ready time (when ETA sync is on).
 */
export function schedulePatientsSmart(cohort: Cohort, config: SimulationConfig): SchedulePlan {
  const useBay = config.prepBay;
  const plan: Record<MachineId, Interval[]> = { 'CT-1': [], 'CT-2': [] };
  const entries: QueueEntry[] = [];
  const buffers: ReservationWindow[] = [];
  const pById = new Map(cohort.patients.map((p) => [p.id, p]));

  // (a) Transfer auto-buffers at predicted CT-ready time
  for (const tr of cohort.transfers) {
    const p = pById.get(tr.patientId)!;
    const dur = expectedOccupancy(p, false);
    if (config.etaSync) {
      const pred = predictCTReadyTime(tr, tr.requestTime, true, p);
      const m = p.lane;
      plan[m].push({ start: pred.ctReady, end: pred.ctReady + dur });
      buffers.push({ machine: m, start: pred.ctReady, end: pred.ctReady + dur, kind: 'transfer-buffer', label: `${tr.id} auto-buffer`, planned: true });
      entries.push({ patientId: p.id, kind: 'transfer', plannedMachine: m, appointment: pred.ctReady, instructedArrival: null, plannedDuration: dur });
    } else {
      entries.push({ patientId: p.id, kind: 'transfer', plannedMachine: p.lane, appointment: null, instructedArrival: null, plannedDuration: dur });
    }
  }

  const scheduled = cohort.patients
    .filter((p) => p.patientClass !== 'Emergency' && p.patientClass !== 'Transfer')
    .sort((a, b) => a.bookingOrder - b.bookingOrder);

  // (b) Emergency buffers — reserved capacity proportional to expected emergencies
  const nBuf = config.emergencyPerDay > 0 ? Math.max(1, Math.round(config.emergencyPerDay * 0.5)) : 0;
  if (nBuf > 0) {
    const load = scheduled.reduce((a, p) => a + expectedOccupancy(p, p.needsIV && !useBay), 0);
    const span = load / 2 + (nBuf * EMERGENCY_BUFFER_MIN) / 2;
    for (let k = 0; k < nBuf; k++) {
      const m: MachineId = k % 2 === 0 ? 'CT-1' : 'CT-2';
      const start = Math.round(DAY_START + 45 + ((k + 0.5) * Math.max(60, span - 60)) / nBuf);
      plan[m].push({ start, end: start + EMERGENCY_BUFFER_MIN });
      buffers.push({ machine: m, start, end: start + EMERGENCY_BUFFER_MIN, kind: 'emergency-buffer', label: 'Emergency buffer', planned: true });
    }
  }

  // (c) First-fit packing by booking order with predicted durations
  for (const p of scheduled) {
    const ivInRoom = p.needsIV && !useBay;
    const dur = expectedOccupancy(p, ivInRoom) * SMART_SLOT_SLACK;
    const own = p.lane;
    let chosen: MachineId = own;
    let start = firstFit(plan[own], DAY_START, dur);
    if (config.laneSplitting) {
      const other: MachineId = own === 'CT-1' ? 'CT-2' : 'CT-1';
      if (other === 'CT-2' || p.ct1Eligible) {
        const s2 = firstFit(plan[other], DAY_START, dur);
        if (s2 + LANE_TOLERANCE_MIN < start) {
          chosen = other;
          start = s2;
        }
      }
    }
    plan[chosen].push({ start, end: start + dur });
    const lead = predictedPreLead(p, useBay) + (p.patientClass === 'OPD' ? 6 : 3);
    entries.push({ patientId: p.id, kind: 'scheduled', plannedMachine: chosen, appointment: start, instructedArrival: start - lead, plannedDuration: dur });
  }
  return { entries, buffers };
}

// ─────────────────────────────────────────────────────────────────────────────
// 8. Discrete Event Simulation
// ─────────────────────────────────────────────────────────────────────────────

type EvKind = 'arrival' | 'checkDone' | 'gownDone' | 'prepDone' | 'ready' | 'machineFree' | 'recheck' | 'emKnown' | 'emAssign' | 'trKnown';

interface SimEv {
  time: number;
  seq: number;
  kind: EvKind;
  pid?: string;
  m?: MachineId;
  bay?: number;
}

const evLess = (a: SimEv, b: SimEv) => a.time < b.time - 1e-9 || (Math.abs(a.time - b.time) <= 1e-9 && a.seq < b.seq);

function heapPush(h: SimEv[], e: SimEv) {
  h.push(e);
  let i = h.length - 1;
  while (i > 0) {
    const p = (i - 1) >> 1;
    if (!evLess(h[i], h[p])) break;
    [h[i], h[p]] = [h[p], h[i]];
    i = p;
  }
}

function heapPop(h: SimEv[]): SimEv | undefined {
  if (!h.length) return undefined;
  const top = h[0];
  const last = h.pop()!;
  if (h.length) {
    h[0] = last;
    let i = 0;
    for (;;) {
      const l = 2 * i + 1;
      const r = l + 1;
      let s = i;
      if (l < h.length && evLess(h[l], h[s])) s = l;
      if (r < h.length && evLess(h[r], h[s])) s = r;
      if (s === i) break;
      [h[i], h[s]] = [h[s], h[i]];
      i = s;
    }
  }
  return top;
}

interface PState {
  p: Patient;
  q: QueueEntry;
  rec: PatientRecord;
  stage: 'pending' | 'pre' | 'bayQueue' | 'bay' | 'ready' | 'room' | 'done';
  readyAt: number;
  assigned: MachineId | null;
  ivDone: boolean;
  em?: EmergencyCase;
  tr?: TransferCase;
}

interface MState {
  busy: boolean;
  busyUntil: number;
  current: PState | null;
  holdStart: number | null;
  holdKind: ReservationWindow['kind'];
  holdLabel: string;
  recheckAt: number;
}

const machineEligible = (p: Patient, m: MachineId) => m === 'CT-2' || p.ct1Eligible;

export const fmtClock = (min: number) => {
  const m = Math.floor(min + 1e-6);
  const h = Math.floor(m / 60) % 24;
  return `${String(h).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
};

export const protocolLabel = (p: Pick<Patient, 'protocol' | 'contrast'>) =>
  PROTOCOLS[p.protocol].emergencyOnly ? PROTOCOLS[p.protocol].name : `${PROTOCOLS[p.protocol].name}${p.contrast ? ' +C' : ' NC'}`;

/**
 * Runs one full simulated day. Deterministic for a given cohort, scenario,
 * config and list of injected emergencies; decisions before an injected
 * emergency's `knownAt` never depend on it, so history is stable on re-run.
 */
export function simulateDailyOperations(
  cohort: Cohort,
  scenario: ScenarioId,
  config: SimulationConfig,
  injected: InjectedEmergency[] = [],
): SimulationResult {
  const smart = scenario === 'smart';
  const useBay = smart && config.prepBay;
  const useSplit = smart && config.laneSplitting;
  const useSync = smart && config.etaSync;

  const patients = [...cohort.patients, ...injected.map((i) => i.patient)];
  const emergencies = [...cohort.emergencies, ...injected.map((i) => i.emergency)].map((e) => ({ ...e }));
  const schedule = smart ? schedulePatientsSmart(cohort, config) : schedulePatientsTraditional(cohort);
  const planById = new Map(schedule.entries.map((q) => [q.patientId, q]));
  const emByPatient = new Map(emergencies.map((e) => [e.patientId, e]));
  const trByPatient = new Map(cohort.transfers.map((t) => [t.patientId, t]));

  const heap: SimEv[] = [];
  let seq = 0;
  const push = (time: number, kind: EvKind, extra: Partial<SimEv> = {}) => heapPush(heap, { time, seq: seq++, kind, ...extra });

  const events: SimEvent[] = [];
  const log = (time: number, type: SimEvent['type'], severity: SimEvent['severity'], message: string, extra: Partial<SimEvent> = {}) =>
    events.push({ time, type, severity, message, ...extra });

  const segments: MachineSegment[] = [];
  const prepSegments: PrepSegment[] = [];
  const reservations: ReservationWindow[] = [...schedule.buffers];

  const states = new Map<string, PState>();
  for (const p of patients) {
    const em = emByPatient.get(p.id);
    const tr = trByPatient.get(p.id);
    const q: QueueEntry =
      planById.get(p.id) ??
      { patientId: p.id, kind: 'emergency', plannedMachine: em?.assignedMachine ?? null, appointment: null, instructedArrival: null, plannedDuration: expectedOccupancy(p, false) };
    const rec: PatientRecord = {
      patientId: p.id,
      patientClass: p.patientClass,
      protocol: p.protocol,
      contrast: p.contrast,
      mobility: p.mobility,
      isolation: p.isolation,
      needsIV: p.needsIV,
      needsEGFR: p.needsEGFR,
      plannedMachine: q.plannedMachine,
      machine: q.plannedMachine ?? 'CT-1',
      rerouted: false,
      appointment: q.appointment,
      instructedArrival: q.instructedArrival,
      knownAt: em ? em.knownAt : tr ? tr.requestTime : -Infinity,
      arrival: NaN,
      checkInEnd: NaN,
      checkEnd: NaN,
      gownEnd: NaN,
      prepStart: NaN,
      prepEnd: NaN,
      bay: null,
      roomIn: NaN,
      scanStart: NaN,
      scanEnd: NaN,
      turnoverEnd: NaN,
      inRoomPrepMin: 0,
      activePreMin: 0,
      waitMin: 0,
      doorToCT: null,
      emergencyId: em?.id,
      transferId: tr?.id,
    };
    states.set(p.id, { p, q, rec, stage: 'pending', readyAt: NaN, assigned: null, ivDone: false, em, tr });

    // arrival
    let arrival: number;
    if (em) arrival = em.arrivalTime;
    else if (tr) arrival = tr.actualArrival;
    else arrival = Math.max(6 * 60, (q.instructedArrival ?? DAY_START) + p.punctuality);
    push(arrival, 'arrival', { pid: p.id });

    if (em && smart) {
      if (em.assignedMachine && em.approvedAt !== undefined) push(em.approvedAt, 'emAssign', { pid: p.id, m: em.assignedMachine });
      else push(em.knownAt, 'emKnown', { pid: p.id });
    }
    if (tr && useSync) push(tr.requestTime, 'trKnown', { pid: p.id });
  }
  push(DAY_START, 'recheck');

  const machines: Record<MachineId, MState> = {
    'CT-1': { busy: false, busyUntil: DAY_START, current: null, holdStart: null, holdKind: 'emergency-hold', holdLabel: '', recheckAt: -1 },
    'CT-2': { busy: false, busyUntil: DAY_START, current: null, holdStart: null, holdKind: 'emergency-hold', holdLabel: '', recheckAt: -1 },
  };
  const bays: (PState | null)[] = Array(PREP_BAY_COUNT).fill(null);
  const bayQueue: PState[] = [];
  const ready: PState[] = [];

  // ── helpers ────────────────────────────────────────────────────────────────
  const markReady = (s: PState, t: number) => {
    s.rec.prepEnd = t;
    s.stage = 'ready';
    s.readyAt = t;
    ready.push(s);
  };

  const tryBays = (t: number) => {
    for (let b = 0; b < bays.length; b++) {
      if (bays[b] || !bayQueue.length) continue;
      bayQueue.sort((a, c) => (a.q.appointment ?? a.rec.arrival) - (c.q.appointment ?? c.rec.arrival));
      const s = bayQueue.shift()!;
      bays[b] = s;
      s.stage = 'bay';
      s.rec.prepStart = t;
      s.rec.bay = b + 1;
      const dur = s.p.durations.iv + BAY_OVERHEAD_MIN;
      s.rec.activePreMin += dur;
      s.ivDone = true;
      prepSegments.push({ bay: b + 1, patientId: s.p.id, start: t, end: t + dur });
      log(t, 'prep', 'info', `${s.p.id} IV cannulation started in Prep Bay ${b + 1}`, { patientId: s.p.id });
      push(t + dur, 'prepDone', { pid: s.p.id, bay: b });
    }
  };

  const recommendMachine = (s: PState, t: number): MachineId => {
    let best: MachineId = s.p.lane;
    let bestScore = Infinity;
    for (const m of MACHINE_IDS) {
      const ms = machines[m];
      const freeAt = ms.busy ? ms.busyUntil : t;
      const score = freeAt + (m === s.p.lane ? 0 : 0.01);
      if (score < bestScore) {
        bestScore = score;
        best = m;
      }
    }
    return best;
  };

  const reservationTarget = (m: MachineId, t: number): { time: number; tol: number; kind: ReservationWindow['kind']; label: string } | null => {
    if (!smart) return null;
    let best: { time: number; tol: number; kind: ReservationWindow['kind']; label: string } | null = null;
    for (const e of emergencies) {
      const s = states.get(e.patientId)!;
      if (s.assigned !== m || s.stage === 'room' || s.stage === 'done' || s.stage === 'ready') continue;
      const readyT = s.stage === 'pending' ? e.arrivalTime + DURATION_MODEL.emergency.directToCT : s.readyAt;
      if (!best || readyT < best.time) best = { time: readyT, tol: 0, kind: 'emergency-hold', label: `Held for ${e.id} (${e.type})` };
    }
    if (useSync) {
      for (const tr of cohort.transfers) {
        const s = states.get(tr.patientId)!;
        if (s.assigned !== m || t < tr.requestTime || s.stage === 'room' || s.stage === 'done' || s.stage === 'ready') continue;
        const readyT = s.stage === 'pending' ? predictCTReadyTime(tr, t, true, s.p).ctReady : s.readyAt;
        if (!best || readyT < best.time) best = { time: readyT, tol: 2, kind: 'transfer-hold', label: `Auto-buffer for ${tr.id}` };
      }
    }
    return best;
  };

  const priorityKey = (s: PState) => (s.tr ? -1e6 + s.readyAt : (s.q.appointment ?? s.readyAt));

  const closeHold = (m: MachineId, t: number) => {
    const ms = machines[m];
    if (ms.holdStart !== null) {
      if (t - ms.holdStart > 0.05) reservations.push({ machine: m, start: ms.holdStart, end: t, kind: ms.holdKind, label: ms.holdLabel, planned: false });
      ms.holdStart = null;
    }
  };

  const startPatient = (s: PState, m: MachineId, t: number, rerouted: boolean) => {
    const p = s.p;
    const r = s.rec;
    const ms = machines[m];
    closeHold(m, t);
    ready.splice(ready.indexOf(s), 1);
    const ivInRoom = p.needsIV && !s.ivDone ? p.durations.iv : 0;
    const extra = !smart && p.patientClass === 'Emergency' ? DURATION_MODEL.emergency.unbriefedTeamExtra : 0;
    r.machine = m;
    r.rerouted = rerouted;
    r.roomIn = t;
    r.inRoomPrepMin = ivInRoom;
    const posStart = t + ivInRoom;
    r.scanStart = posStart + p.durations.positioning + extra + p.durations.contrastSetup;
    r.scanEnd = r.scanStart + p.durations.scan;
    r.turnoverEnd = r.scanEnd + p.durations.turnover;
    if (ivInRoom > 0) segments.push({ machine: m, patientId: p.id, kind: 'inroom-prep', start: t, end: posStart, patientClass: p.patientClass });
    segments.push({ machine: m, patientId: p.id, kind: 'positioning', start: posStart, end: r.scanStart, patientClass: p.patientClass });
    segments.push({ machine: m, patientId: p.id, kind: 'scan', start: r.scanStart, end: r.scanEnd, patientClass: p.patientClass });
    segments.push({ machine: m, patientId: p.id, kind: 'turnover', start: r.scanEnd, end: r.turnoverEnd, patientClass: p.patientClass });
    s.stage = 'room';
    ms.busy = true;
    ms.busyUntil = r.turnoverEnd;
    ms.current = s;
    push(r.turnoverEnd, 'machineFree', { m });

    const label = protocolLabel(p);
    if (s.em) {
      r.doorToCT = r.scanStart - r.arrival;
      log(t, 'emergency', 'critical', `${s.em.id} ${s.em.type} into ${m} — door-to-CT ${r.doorToCT.toFixed(1)} min`, { machine: m, patientId: p.id });
    } else {
      log(t, 'room-in', 'info', `${p.id} room-in ${m} · ${label}${ivInRoom > 0 ? ' · IV in room' : ''}`, { machine: m, patientId: p.id });
    }
    if (rerouted && s.q.plannedMachine) {
      log(t, 'reroute', 'warning', `Dynamic Assist: ${p.id} re-routed ${s.q.plannedMachine} → ${m} (lane overflow)`, { machine: m, patientId: p.id });
    }
    log(r.scanEnd, 'scan-end', 'success', `${p.id} scan complete on ${m} (${p.durations.scan.toFixed(1)} min scan, ${(r.turnoverEnd - r.roomIn).toFixed(0)} min room)`, { machine: m, patientId: p.id });
  };

  type Pick = { s: PState; rerouted: boolean } | null;

  const choose = (m: MachineId, t: number, pass: 1 | 2): Pick => {
    if (!smart) {
      if (pass === 2) return null;
      const em = ready.filter((s) => s.em).sort((a, b) => a.readyAt - b.readyAt)[0];
      if (em) return { s: em, rerouted: false };
      const own = ready.filter((s) => !s.em && s.q.plannedMachine === m).sort((a, b) => priorityKey(a) - priorityKey(b));
      return own[0] ? { s: own[0], rerouted: false } : null;
    }
    const em = ready.filter((s) => s.em && s.assigned === m).sort((a, b) => a.readyAt - b.readyAt)[0];
    if (em) return { s: em, rerouted: false };
    const target = reservationTarget(m, t);
    const fits = (s: PState) => !target || t + expectedOccupancy(s.p, s.p.needsIV && !s.ivDone) <= target.time + target.tol;
    const home = (s: PState) => s.assigned ?? s.q.plannedMachine;
    if (pass === 1) {
      const own = ready.filter((s) => !s.em && home(s) === m).sort((a, b) => priorityKey(a) - priorityKey(b));
      for (const s of own) if (fits(s)) return { s, rerouted: false };
      return null;
    }
    if (!useSplit) return null;
    const other = ready
      .filter((s) => !s.em && home(s) !== m && machineEligible(s.p, m))
      .sort((a, b) => priorityKey(a) - priorityKey(b));
    for (const s of other) if (fits(s)) return { s, rerouted: true };
    return null;
  };

  const dispatch = (t: number) => {
    if (t < DAY_START - 1e-9) return;
    for (const pass of [1, 2] as const) {
      for (const m of MACHINE_IDS) {
        if (machines[m].busy) continue;
        const pick = choose(m, t, pass);
        if (pick) startPatient(pick.s, m, t, pick.rerouted);
      }
    }
    if (!smart) return;
    // Reserved-capacity holds: idle machine with waiting candidates that do not fit before a reservation
    for (const m of MACHINE_IDS) {
      const ms = machines[m];
      if (ms.busy) continue;
      const target = reservationTarget(m, t);
      const home = (s: PState) => s.assigned ?? s.q.plannedMachine;
      const waiting = ready.some((s) => !s.em && (home(s) === m || (useSplit && machineEligible(s.p, m))));
      if (target && waiting) {
        if (ms.holdStart === null) {
          ms.holdStart = t;
          ms.holdKind = target.kind;
          ms.holdLabel = target.label;
          log(t, 'hold', 'warning', `${m} holding capacity — ${target.label}, expected ${fmtClock(target.time)}`, { machine: m });
        }
        const next = Math.min(target.time, t + 1);
        if (ms.recheckAt <= t + 1e-9 || next < ms.recheckAt - 1e-9) {
          ms.recheckAt = next;
          push(next, 'recheck');
        }
      } else {
        closeHold(m, t);
      }
    }
  };

  // ── event loop ─────────────────────────────────────────────────────────────
  let guard = 0;
  for (let ev = heapPop(heap); ev; ev = heapPop(heap)) {
    if (++guard > 200_000 || ev.time > 40 * 60) break;
    const t = ev.time;
    const s = ev.pid ? states.get(ev.pid) : undefined;
    switch (ev.kind) {
      case 'arrival': {
        if (!s) break;
        const p = s.p;
        const r = s.rec;
        r.arrival = t;
        s.stage = 'pre';
        if (s.em) {
          let dt: number;
          if (smart) dt = s.em.preAlertLeadMin > 0 || s.em.injected ? DURATION_MODEL.emergency.directToCT : 0.35 * p.durations.checkIn + DURATION_MODEL.emergency.walkInAlert;
          else dt = p.durations.checkIn + DURATION_MODEL.emergency.transportTraditional;
          r.checkInEnd = r.checkEnd = r.gownEnd = r.prepStart = t + dt;
          r.activePreMin = dt;
          log(t, 'emergency', 'critical', `${s.em.id} ${s.em.type} arrived at ED door${smart && s.em.preAlertLeadMin > 0 ? ' — direct-to-CT (pre-alerted)' : ''}`, { patientId: p.id });
          push(t + dt, 'ready', { pid: p.id });
        } else if (s.tr && useSync) {
          const dt = TRANSFER_HANDOVER_SYNC_MIN;
          r.checkInEnd = r.checkEnd = r.gownEnd = r.prepStart = t + dt;
          r.activePreMin = dt;
          s.ivDone = true; // IV placed at referring hospital per pre-transfer checklist
          log(t, 'transfer', 'success', `${s.tr.id} arrived from ${s.tr.sourceHospital} — pre-registered, direct handover to CT`, { patientId: p.id });
          push(t + dt, 'ready', { pid: p.id });
        } else {
          const checkIn = p.durations.checkIn + p.durations.registrationManual;
          const lab = p.durations.lab;
          r.checkInEnd = t + checkIn;
          r.activePreMin = checkIn + lab;
          if (s.tr) log(t, 'transfer', 'warning', `${s.tr.id} arrived from ${s.tr.sourceHospital} — manual registration${lab > 0 ? ' + repeat eGFR' : ''}`, { patientId: p.id });
          else log(t, 'arrival', 'info', `${p.id} arrived (${p.patientClass} · ${protocolLabel(p)})`, { patientId: p.id });
          push(t + checkIn + lab, 'checkDone', { pid: p.id });
        }
        break;
      }
      case 'checkDone': {
        if (!s) break;
        s.rec.checkEnd = t;
        s.rec.activePreMin += s.p.durations.gown;
        push(t + s.p.durations.gown, 'gownDone', { pid: s.p.id });
        break;
      }
      case 'gownDone': {
        if (!s) break;
        s.rec.gownEnd = t;
        if (useBay && s.p.needsIV && !s.ivDone) {
          s.stage = 'bayQueue';
          bayQueue.push(s);
          tryBays(t);
        } else {
          s.rec.prepStart = t;
          markReady(s, t);
          dispatch(t);
        }
        break;
      }
      case 'prepDone': {
        if (!s || ev.bay === undefined) break;
        bays[ev.bay] = null;
        markReady(s, t);
        tryBays(t);
        dispatch(t);
        break;
      }
      case 'ready': {
        if (!s) break;
        markReady(s, t);
        dispatch(t);
        break;
      }
      case 'machineFree': {
        if (!ev.m) break;
        const ms = machines[ev.m];
        if (ms.current) ms.current.stage = 'done';
        ms.busy = false;
        ms.current = null;
        dispatch(t);
        break;
      }
      case 'recheck': {
        for (const m of MACHINE_IDS) if (machines[m].recheckAt <= t + 1e-9) machines[m].recheckAt = -1;
        dispatch(t);
        break;
      }
      case 'emKnown': {
        if (!s || !s.em) break;
        const m = recommendMachine(s, t);
        const lead = s.em.preAlertLeadMin;
        log(t, 'emergency', 'critical', lead > 0 ? `EMS pre-alert: ${s.em.id} ${s.em.type}, ETA ${lead} min — AI recommends ${m}` : `${s.em.id} ${s.em.type} triaged in ED — AI recommends ${m}`, { machine: m, patientId: s.p.id });
        push(t + APPROVAL_LATENCY_MIN, 'emAssign', { pid: s.p.id, m });
        break;
      }
      case 'emAssign': {
        if (!s || !s.em || !ev.m) break;
        s.assigned = ev.m;
        s.em.assignedMachine = ev.m;
        s.em.approvedAt = t;
        s.rec.plannedMachine = ev.m;
        log(t, 'emergency', 'critical', `Chief Radiographer approved route ${s.em.id} → ${ev.m}${s.em.injected ? '' : ' (modelled approval)'} · active scans not interrupted`, { machine: ev.m, patientId: s.p.id });
        dispatch(t);
        break;
      }
      case 'trKnown': {
        if (!s || !s.tr) break;
        s.assigned = s.q.plannedMachine ?? s.p.lane;
        const pred = predictCTReadyTime(s.tr, t, true, s.p);
        log(t, 'transfer', 'info', `Referral accepted: ${s.tr.id} from ${s.tr.sourceHospital} — auto-buffer on ${s.assigned} ~${fmtClock(pred.ctReady)}`, { machine: s.assigned, patientId: s.p.id });
        break;
      }
    }
  }
  for (const m of MACHINE_IDS) closeHold(m, machines[m].busyUntil);

  // ── transfer milestones (analytic, from the simulated ambulance model) ──────
  for (const tr of cohort.transfers) {
    const pre = predictPatientArrival(tr, tr.departureTime);
    log(tr.departureTime, 'transfer', 'info', `${tr.id} ambulance departed ${tr.sourceHospital} — ETA ${fmtClock(pre.eta)} ± ${Math.round(pre.uncertainty)} min`, { patientId: tr.patientId });
    for (const { time, event } of trafficEventTimes(tr)) {
      const before = predictPatientArrival(tr, time - 0.01).eta;
      const after = predictPatientArrival(tr, time + 0.25).eta;
      log(time, 'transfer', 'warning', `${tr.id} ${event.label} — ETA revised to ${fmtClock(after)} (${after - before >= 0 ? '+' : ''}${(after - before).toFixed(0)} min)`, { patientId: tr.patientId });
    }
    if (useSync) {
      const notifyAt = Math.max(tr.departureTime, tr.actualArrival - TRANSFER_NOTIFY_LEAD_MIN);
      log(notifyAt, 'transfer', 'info', `Receiving team notified: ${tr.id} ETA ≤ ${TRANSFER_NOTIFY_LEAD_MIN} min — stretcher team, injector & protocol ready`, { patientId: tr.patientId });
    }
  }

  // ── finalize records ───────────────────────────────────────────────────────
  const records: PatientRecord[] = [];
  for (const s of states.values()) {
    const r = s.rec;
    if (!Number.isFinite(r.roomIn)) continue; // not served (should not happen)
    r.waitMin = Math.max(0, r.roomIn - r.arrival - r.activePreMin);
    if (s.em) r.plannedMachine = s.assigned ?? r.machine;
    records.push(r);
  }
  records.sort((a, b) => a.roomIn - b.roomIn);
  events.sort((a, b) => a.time - b.time);

  const transfers: TransferOutcome[] = cohort.transfers.map((tr) => {
    const r = records.find((x) => x.patientId === tr.patientId)!;
    return { transferId: tr.id, patientId: tr.patientId, arrival: r.arrival, ctReady: r.prepEnd, roomIn: r.roomIn, arrivalToCT: r.roomIn - r.arrival };
  });

  const result: SimulationResult = {
    scenario,
    config,
    cohortFingerprint: cohort.fingerprint,
    plan: schedule.entries,
    records,
    segments,
    prepSegments,
    reservations,
    events,
    emergencies,
    transfers,
    kpis: {} as ScenarioKpis,
  };
  result.kpis = computeKpis(result);
  return result;
}

// ─────────────────────────────────────────────────────────────────────────────
// 9. KPI calculations
// ─────────────────────────────────────────────────────────────────────────────

/** Share of [from, to] each CT room was occupied (room-in → turnover end). */
export function calculateMachineUtilization(records: PatientRecord[], from: number, to: number): Record<MachineId, number> {
  const span = Math.max(1, to - from);
  const out: Record<MachineId, number> = { 'CT-1': 0, 'CT-2': 0 };
  for (const r of records) {
    const busy = Math.max(0, Math.min(r.turnoverEnd, to) - Math.max(r.roomIn, from));
    out[r.machine] += busy;
  }
  return { 'CT-1': out['CT-1'] / span, 'CT-2': out['CT-2'] / span };
}

/**
 * Waiting time = time in department not spent in active check-in, lab, changing
 * or IV preparation (arrival → room-in minus active pre-scan processing).
 * Emergencies are reported separately as door-to-CT.
 */
export function calculateAverageWaitingTime(records: PatientRecord[]): number {
  return mean(records.filter((r) => r.patientClass !== 'Emergency').map((r) => r.waitMin));
}

export function calculateEmergencyDoorToCT(records: PatientRecord[]): { avg: number | null; p90: number | null; values: { id: string; value: number }[] } {
  const em = records.filter((r) => r.doorToCT !== null);
  if (!em.length) return { avg: null, p90: null, values: [] };
  const vals = em.map((r) => r.doorToCT as number);
  return { avg: mean(vals), p90: percentile(vals, 0.9), values: em.map((r) => ({ id: r.emergencyId ?? r.patientId, value: r.doorToCT as number })) };
}

/**
 * Throughput capacity = patients completed per operating hour achieved by the
 * scenario × the standard 11-hour service window. Also returns the actual
 * count completed within the window.
 */
export function calculateThroughput(records: PatientRecord[], dayEnd: number): { capacity: number; completedWithinHours: number } {
  const hours = Math.max(0.5, (dayEnd - DAY_START) / 60);
  return {
    capacity: (records.length / hours) * SERVICE_WINDOW_HOURS,
    completedWithinHours: records.filter((r) => r.scanEnd <= SERVICE_WINDOW_END).length,
  };
}

function computeKpis(res: SimulationResult): ScenarioKpis {
  const recs = res.records;
  const nonEm = recs.filter((r) => r.patientClass !== 'Emergency');
  const waits = nonEm.map((r) => r.waitMin);
  const dayEnd = Math.max(...recs.map((r) => r.turnoverEnd));
  const firstStart = Math.min(...recs.map((r) => r.roomIn));
  const door = calculateEmergencyDoorToCT(recs);
  const thr = calculateThroughput(recs, dayEnd);
  const machineCounts: Record<MachineId, number> = { 'CT-1': 0, 'CT-2': 0 };
  for (const r of recs) machineCounts[r.machine]++;
  return {
    totalPatients: recs.length,
    avgWait: calculateAverageWaitingTime(recs),
    medianWait: median(waits),
    p90Wait: percentile(waits, 0.9),
    operatingHours: (dayEnd - DAY_START) / 60,
    firstStart,
    dayEnd,
    emergencyDoorToCT: door.avg,
    emergencyDoorToCTP90: door.p90,
    throughputCapacity: thr.capacity,
    completedWithinHours: thr.completedWithinHours,
    utilization: calculateMachineUtilization(recs, DAY_START, dayEnd),
    machineCounts,
    reroutedCount: recs.filter((r) => r.rerouted).length,
    overtimeMin: Math.max(0, dayEnd - SERVICE_WINDOW_END),
    avgRoomTime: mean(recs.map((r) => r.turnoverEnd - r.roomIn)),
    avgScanTime: mean(recs.map((r) => r.scanEnd - r.scanStart)),
  };
}

export function compareSimulationResults(traditional: SimulationResult, smart: SimulationResult): ComparisonResult {
  const a = traditional.kpis;
  const b = smart.kpis;
  const mk = (key: string, label: string, unit: string, ta: number | null, sb: number | null, better: 'lower' | 'higher'): KpiDelta => ({
    key,
    label,
    unit,
    traditional: ta,
    smart: sb,
    better,
    improvementPct: ta === null || sb === null || ta === 0 ? null : better === 'lower' ? ((ta - sb) / ta) * 100 : ((sb - ta) / ta) * 100,
  });
  const avgUtil = (k: ScenarioKpis) => (k.utilization['CT-1'] + k.utilization['CT-2']) / 2;
  return {
    traditional,
    smart,
    identicalInputs: traditional.cohortFingerprint === smart.cohortFingerprint,
    deltas: [
      mk('avgWait', 'Average Waiting Time', 'min', a.avgWait, b.avgWait, 'lower'),
      mk('operatingHours', 'Total Daily Operating Time', 'hrs', a.operatingHours, b.operatingHours, 'lower'),
      mk('doorToCT', 'Emergency Door-to-CT', 'min', a.emergencyDoorToCT, b.emergencyDoorToCT, 'lower'),
      mk('throughput', 'Daily Throughput Capacity', '/day', a.throughputCapacity, b.throughputCapacity, 'higher'),
      mk('utilization', 'CT Utilization (avg)', '%', avgUtil(a) * 100, avgUtil(b) * 100, 'higher'),
      mk('withinHours', 'Completed Within Hours', 'pts', a.completedWithinHours, b.completedWithinHours, 'higher'),
    ],
  };
}

/** Convenience: generate cohort once, run both scenarios on identical inputs. */
export function runComparison(config: SimulationConfig): { cohort: Cohort; comparison: ComparisonResult } {
  const cohort = generateCohort(config);
  const traditional = simulateDailyOperations(cohort, 'traditional', config);
  const smart = simulateDailyOperations(cohort, 'smart', config);
  return { cohort, comparison: compareSimulationResults(traditional, smart) };
}

export function hourlyFlow(trad: SimulationResult, smart: SimulationResult) {
  const last = Math.ceil(Math.max(trad.kpis.dayEnd, smart.kpis.dayEnd) / 60);
  const rows: { hour: string; tradArrivals: number; smartArrivals: number; tradDone: number; smartDone: number }[] = [];
  for (let h = 7; h < Math.max(21, last); h++) {
    const inHour = (v: number) => v >= h * 60 && v < (h + 1) * 60;
    rows.push({
      hour: `${String(h).padStart(2, '0')}:00`,
      tradArrivals: trad.records.filter((r) => inHour(r.arrival)).length,
      smartArrivals: smart.records.filter((r) => inHour(r.arrival)).length,
      tradDone: trad.records.filter((r) => inHour(r.scanEnd)).length,
      smartDone: smart.records.filter((r) => inHour(r.scanEnd)).length,
    });
  }
  return rows;
}

// ─────────────────────────────────────────────────────────────────────────────
// 10. Process mining & bottleneck detection
// ─────────────────────────────────────────────────────────────────────────────

export function stageDuration(r: PatientRecord, stage: StageId | 'queue'): number {
  switch (stage) {
    case 'prescan':
      return r.checkEnd - r.arrival;
    case 'prep':
      return r.prepEnd - r.checkEnd;
    case 'queue':
      return r.roomIn - r.prepEnd;
    case 'positioning':
      return r.scanStart - r.roomIn;
    case 'scan':
      return r.scanEnd - r.scanStart;
    case 'turnover':
      return r.turnoverEnd - r.scanEnd;
  }
}

export function detectBottlenecks(records: PatientRecord[]): BottleneckMetric[] {
  const totalTime = records.reduce((a, r) => a + (r.turnoverEnd - r.arrival), 0) || 1;
  const rows: BottleneckMetric[] = [];
  const stageIds: (StageId | 'queue')[] = ['prescan', 'prep', 'positioning', 'scan', 'turnover', 'queue'];
  for (const id of stageIds) {
    const vals = records.map((r) => Math.max(0, stageDuration(r, id)));
    const target = id === 'queue' ? 10 : STAGES.find((s) => s.id === id)!.targetMin;
    const m = mean(vals);
    const p90 = percentile(vals, 0.9);
    const score = target ? Math.max(m / target, (p90 / target) * 0.75) : 0;
    rows.push({
      stage: id,
      label: id === 'queue' ? 'Queue waiting (between stages)' : STAGES.find((s) => s.id === id)!.label,
      mean: m,
      median: median(vals),
      p90,
      share: vals.reduce((a, b) => a + b, 0) / totalTime,
      target,
      score,
      isBottleneck: records.length > 0 && score > 1,
      isActive: false,
      count: records.length,
    });
  }
  const stagesOnly = rows.filter((r) => r.stage !== 'queue' && r.isBottleneck);
  if (stagesOnly.length) stagesOnly.reduce((a, b) => (b.score > a.score ? b : a)).isActive = true;
  return rows;
}

// ─────────────────────────────────────────────────────────────────────────────
// 11. Bottleneck insights (generated from simulation output)
// ─────────────────────────────────────────────────────────────────────────────

export function generateInsights(cmp: ComparisonResult, cohort: Cohort): Insight[] {
  const T = cmp.traditional;
  const S = cmp.smart;
  const out: Insight[] = [];

  // IV preparation
  const tradIV = T.records.filter((r) => r.inRoomPrepMin > 0);
  const ivRoomMin = tradIV.reduce((a, r) => a + r.inRoomPrepMin, 0);
  const smartIVRoom = S.records.reduce((a, r) => a + r.inRoomPrepMin, 0);
  const bayWaits = S.records.filter((r) => r.bay !== null).map((r) => r.prepStart - r.gownEnd);
  const bayP90 = percentile(bayWaits, 0.9);
  out.push({
    id: 'iv',
    title: 'IV preparation inside the CT room',
    category: 'IV Preparation',
    severity: ivRoomMin - smartIVRoom > 120 ? 'high' : 'medium',
    issue: `${tradIV.length} contrast patients had IV cannulation inside the room in the traditional flow (avg ${mean(tradIV.map((r) => r.inRoomPrepMin)).toFixed(1)} min each).`,
    metric: `${Math.round(ivRoomMin - smartIVRoom)} min`,
    metricLabel: 'CT room-minutes released per day',
    impact: `≈ ${((ivRoomMin - smartIVRoom) / Math.max(1, S.kpis.avgRoomTime)).toFixed(0)} extra scans of capacity. ${bayWaits.length ? `Prep-bay queue P90 is ${bayP90.toFixed(1)} min.` : 'Prep Bay is OFF in Scenario B.'}`,
    intervention: bayP90 > 6 ? 'Add a 4th prep bay or a floating IV nurse during the 09:00–11:00 peak.' : 'Keep 3 prep bays staffed; ask wards to place IV lines before transport.',
  });

  // ICU positioning
  const icu = S.records.filter((r) => r.mobility === 'icu');
  const amb = S.records.filter((r) => r.mobility === 'ambulatory');
  const icuPos = mean(icu.map((r) => r.scanStart - r.roomIn));
  const ambPos = mean(amb.map((r) => r.scanStart - r.roomIn));
  const icuRoomShare = icu.reduce((a, r) => a + r.turnoverEnd - r.roomIn, 0) / Math.max(1, S.records.filter((r) => r.machine === 'CT-2').reduce((a, r) => a + r.turnoverEnd - r.roomIn, 0));
  out.push({
    id: 'icu',
    title: 'ICU positioning delays',
    category: 'ICU Positioning',
    severity: icuPos > 3 * Math.max(1, ambPos) ? 'high' : 'medium',
    issue: `ICU patients spend ${icuPos.toFixed(1)} min in room-in & positioning versus ${ambPos.toFixed(1)} min for walk-in OPD (${icu.length} ICU cases).`,
    metric: `${(icuPos / Math.max(0.1, ambPos)).toFixed(1)}×`,
    metricLabel: 'ICU vs OPD positioning time',
    impact: `ICU cases use ${(icuRoomShare * 100).toFixed(0)}% of CT-2 room time with only ${((icu.length / Math.max(1, S.kpis.machineCounts['CT-2'])) * 100).toFixed(0)}% of its patients.`,
    intervention: 'Book ICU scans into protected CT-2 windows and dispatch the ICU transport team at predicted CT-ready − 15 min.',
  });

  // Uneven workload
  const gapT = Math.abs(T.kpis.utilization['CT-1'] - T.kpis.utilization['CT-2']) * 100;
  const gapS = Math.abs(S.kpis.utilization['CT-1'] - S.kpis.utilization['CT-2']) * 100;
  out.push({
    id: 'workload',
    title: 'Uneven CT workload',
    category: 'CT Workload',
    severity: gapT > 20 ? 'high' : gapT > 10 ? 'medium' : 'low',
    issue: `Static lanes leave CT-1 at ${(T.kpis.utilization['CT-1'] * 100).toFixed(0)}% and CT-2 at ${(T.kpis.utilization['CT-2'] * 100).toFixed(0)}% utilization (${T.kpis.machineCounts['CT-1']} vs ${T.kpis.machineCounts['CT-2']} patients).`,
    metric: `${gapT.toFixed(0)} → ${gapS.toFixed(0)} pts`,
    metricLabel: 'Utilization gap, traditional → smart',
    impact: `Smart flow re-routed ${S.kpis.reroutedCount} eligible patients and finished ${((T.kpis.dayEnd - S.kpis.dayEnd) / 60).toFixed(1)} h earlier.`,
    intervention: S.config.laneSplitting ? 'Keep Dynamic Lane Splitting on; review CT-1 eligibility (isolation / ICU) monthly.' : 'Enable Dynamic Lane Splitting so idle CT-1 absorbs eligible CT-2 overflow.',
  });

  // Transfer ETA uncertainty
  const errs = cohort.transfers.map((tr) => Math.abs(predictPatientArrival(tr, tr.departureTime).eta - tr.actualArrival));
  const late = cohort.transfers.map((tr) => Math.abs(predictPatientArrival(tr, Math.max(tr.departureTime, tr.actualArrival - 15)).eta - tr.actualArrival));
  const delays = cohort.transfers.reduce((a, tr) => a + tr.trafficEvents.reduce((x, e) => x + e.delayMin, 0), 0);
  const tTrad = mean(T.transfers.map((x) => x.arrivalToCT));
  const tSmart = mean(S.transfers.map((x) => x.arrivalToCT));
  out.push({
    id: 'transfer',
    title: 'Transfer ETA uncertainty',
    category: 'Transfer ETA',
    severity: mean(errs) > 8 ? 'high' : 'medium',
    issue: `ETA error at departure averages ${mean(errs).toFixed(1)} min across ${cohort.transfers.length} transfers (${delays.toFixed(0)} min of simulated traffic delay).`,
    metric: `${mean(errs).toFixed(1)} → ${mean(late).toFixed(1)} min`,
    metricLabel: 'ETA error: departure → T-15 min',
    impact: `Arrival-to-CT: ${tTrad.toFixed(0)} min traditional vs ${tSmart.toFixed(0)} min smart${S.config.etaSync ? '' : ' (ETA Sync OFF)'}.`,
    intervention: 'Hold auto-buffer at the upper ETA band and lock the slot only inside T-15 min, when prediction error is smallest.',
  });

  // Emergency congestion
  const em = S.emergencies;
  let peak = 0;
  for (const e of em) peak = Math.max(peak, em.filter((x) => x.arrivalTime >= e.arrivalTime && x.arrivalTime < e.arrivalTime + 120).length);
  const holdMin = S.reservations.filter((r) => !r.planned && r.kind === 'emergency-hold').reduce((a, r) => a + r.end - r.start, 0);
  out.push({
    id: 'emergency',
    title: 'Emergency congestion',
    category: 'Emergency',
    severity: em.length === 0 ? 'low' : (T.kpis.emergencyDoorToCT ?? 0) > 15 ? 'high' : 'medium',
    issue: em.length
      ? `${em.length} emergencies today, up to ${peak} within a 2-hour window; ${em.filter((e) => e.preAlertLeadMin === 0).length} arrived without EMS pre-alert.`
      : 'No emergency events in this cohort — set Emergency Cases/Day above 0 to evaluate.',
    metric: em.length ? `${(T.kpis.emergencyDoorToCT ?? 0).toFixed(0)} → ${(S.kpis.emergencyDoorToCT ?? 0).toFixed(0)} min` : '—',
    metricLabel: 'Door-to-CT, traditional → smart',
    impact: em.length ? `Smart flow held ${holdMin.toFixed(0)} min of reserved capacity in total — no active scan was interrupted.` : 'Emergency buffers still reserve capacity that elective patients can use.',
    intervention: 'Keep EMS pre-alert → 1-click routing; add walk-in stroke alert from ED triage to cut un-alerted door-to-CT.',
  });
  return out;
}

// ─────────────────────────────────────────────────────────────────────────────
// 12. Live orchestrator helpers (state at simulated time t)
// ─────────────────────────────────────────────────────────────────────────────

export interface LiveScenario {
  config: SimulationConfig;
  cohort: Cohort;
  startTime: number;
}

/** Live day: smart flow, emergencies earlier in the day only (later ones are injected by a human). */
export function createLiveScenario(seed: number = DEFAULT_SEED): LiveScenario {
  const config: SimulationConfig = { ...DEFAULT_CONFIG, seed, emergencyPerDay: 2 };
  const base = generateCohort({ ...config, emergencyPerDay: 0 });
  const tr = [...base.transfers].sort((a, b) => Math.abs(a.departureTime - LIVE_TARGET_START) - Math.abs(b.departureTime - LIVE_TARGET_START))[0];
  const startTime = Math.round(clamp(tr ? tr.departureTime + 8 : LIVE_TARGET_START, 12 * 60 + 30, 14 * 60 + 30));
  const cohort = generateCohort(config, { from: DAY_START + 40, to: startTime - 60 });
  // Demo script: guarantee the ambulance en route at the start of the live view meets
  // one traffic event, so the ETA revision behaviour is visible. Still fully synthetic.
  const anchor = cohort.transfers.find((x) => x.id === tr?.id);
  if (anchor && anchor.trafficEvents.length === 0) {
    anchor.trafficEvents = [{ atProgress: 0.42, delayMin: 6.5, label: 'Collision ahead — slow traffic' }];
    anchor.actualArrival = anchor.departureTime + travelTime(anchor);
    cohort.fingerprint = cohortFingerprint(cohort.patients, cohort.emergencies, cohort.transfers);
  }
  return { config, cohort, startTime };
}

export function createInjectedEmergency(t: number, type: EmergencyType, machine: MachineId, index: number, seed: number): InjectedEmergency {
  const rng = createRng(seed * 15485863 + index * 7907 + 1);
  const patient = buildEmergencyPatient(type, 500 + index, rng, new Set(), 'EI');
  const id = `ER-L${index + 1}`;
  patient.emergencyId = id;
  return {
    patient,
    emergency: { id, patientId: patient.id, type, arrivalTime: t, preAlertLeadMin: 0, knownAt: t, injected: true, assignedMachine: machine, approvedAt: t },
  };
}

export type LiveStage = StageId | 'idle';

export interface MachineLiveState {
  machine: MachineId;
  current: PatientRecord | null;
  stage: LiveStage;
  stageEnd: number;
  next: PatientRecord | null;
  hold: ReservationWindow | null;
  completed: number;
  overflowIn: number;
  utilization: number;
}

export function getMachineLiveState(res: SimulationResult, m: MachineId, t: number): MachineLiveState {
  const onM = res.records.filter((r) => r.machine === m);
  const current = onM.find((r) => r.roomIn <= t && t < r.turnoverEnd) ?? null;
  let stage: LiveStage = 'idle';
  let stageEnd = t;
  if (current) {
    if (t < current.scanStart) {
      stage = 'positioning';
      stageEnd = current.scanStart;
    } else if (t < current.scanEnd) {
      stage = 'scan';
      stageEnd = current.scanEnd;
    } else {
      stage = 'turnover';
      stageEnd = current.turnoverEnd;
    }
  }
  const next = onM.filter((r) => r.roomIn > t && r.knownAt <= t && (r.patientClass !== 'Emergency' || (r.emergencyId ? true : false))).sort((a, b) => a.roomIn - b.roomIn)[0] ?? null;
  const hold = res.reservations.find((w) => !w.planned && w.machine === m && w.start <= t && t < w.end) ?? null;
  return {
    machine: m,
    current,
    stage,
    stageEnd,
    next,
    hold,
    completed: onM.filter((r) => r.scanEnd <= t).length,
    overflowIn: onM.filter((r) => r.rerouted && r.roomIn <= t).length,
    utilization: calculateMachineUtilization(onM, DAY_START, Math.max(DAY_START + 1, t))[m],
  };
}

export type PrepPhase = 'Check-in & screening' | 'eGFR lab pending' | 'Changing / metal removal' | 'Waiting for prep bay' | 'IV cannulation' | 'CT-ready';

export interface PrepLiveItem {
  record: PatientRecord;
  patient: Patient;
  phase: PrepPhase;
  progress: number;
  ivStatus: { label: string; tone: 'neutral' | 'progress' | 'done' | 'pending' };
  egfrStatus: { label: string; tone: 'neutral' | 'progress' | 'done' | 'warn' };
  metalStatus: { label: string; tone: 'neutral' | 'progress' | 'done' };
}

export function getPrepBayLiveState(res: SimulationResult, patients: Map<string, Patient>, t: number) {
  const inDept = res.records
    .filter((r) => r.patientClass !== 'Emergency' && r.arrival <= t && t < r.roomIn)
    .sort((a, b) => a.roomIn - b.roomIn);
  const items: PrepLiveItem[] = inDept.map((r) => {
    const p = patients.get(r.patientId)!;
    let phase: PrepPhase;
    if (t < r.checkInEnd) phase = 'Check-in & screening';
    else if (t < r.checkEnd) phase = 'eGFR lab pending';
    else if (t < r.gownEnd) phase = 'Changing / metal removal';
    else if (r.bay !== null && t < r.prepStart) phase = 'Waiting for prep bay';
    else if (r.bay !== null && t < r.prepEnd) phase = 'IV cannulation';
    else phase = 'CT-ready';
    const total = Math.max(0.1, r.prepEnd - r.arrival);
    const ivStatus: PrepLiveItem['ivStatus'] = !r.contrast
      ? { label: 'Not required', tone: 'neutral' }
      : !p.needsIV
        ? { label: 'Line in situ', tone: 'done' }
        : r.bay !== null
          ? t >= r.prepEnd
            ? { label: `Inserted · Bay ${r.bay}`, tone: 'done' }
            : t >= r.prepStart
              ? { label: `Inserting · Bay ${r.bay}`, tone: 'progress' }
              : { label: 'Queued for bay', tone: 'pending' }
          : { label: 'In-room at scan', tone: 'pending' };
    const egfrStatus: PrepLiveItem['egfrStatus'] = !r.contrast
      ? { label: 'N/A', tone: 'neutral' }
      : !p.needsEGFR
        ? { label: 'Recent result', tone: 'done' }
        : t < r.checkEnd
          ? { label: 'Lab pending', tone: 'progress' }
          : { label: `${p.egfr} mL/min`, tone: (p.egfr ?? 99) < 45 ? 'warn' : 'done' };
    const metalStatus: PrepLiveItem['metalStatus'] = !p.metalRemoval
      ? { label: 'Not required', tone: 'neutral' }
      : t >= r.gownEnd
        ? { label: 'Removed', tone: 'done' }
        : t >= r.checkEnd
          ? { label: 'Removing', tone: 'progress' }
          : { label: 'Pending', tone: 'neutral' };
    return { record: r, patient: p, phase, progress: clamp((t - r.arrival) / total, 0, 1), ivStatus, egfrStatus, metalStatus };
  });
  const bays = Array.from({ length: PREP_BAY_COUNT }, (_, i) => {
    const seg = res.prepSegments.find((s) => s.bay === i + 1 && s.start <= t && t < s.end);
    return seg ? { patientId: seg.patientId, start: seg.start, end: seg.end } : null;
  });
  return {
    items,
    bays,
    waitingForBay: items.filter((i) => i.phase === 'Waiting for prep bay').length,
    readyWaiting: items.filter((i) => i.phase === 'CT-ready').length,
  };
}

export interface LiveKpis {
  completed: number;
  total: number;
  emergenciesHandled: number;
  avgWait: number;
  baselineWait: number;
  utilization: Record<MachineId, number>;
  bottleneck: BottleneckMetric | null;
  bottleneckLabel: string;
  bottleneckDetail: string;
  bottleneckSeverity: 'ok' | 'watch' | 'alert';
}

export function getLiveKpis(res: SimulationResult, baseline: SimulationResult, t: number, prep: { waitingForBay: number; readyWaiting: number }): LiveKpis {
  const nonEm = res.records.filter((r) => r.patientClass !== 'Emergency');
  // Waiting so far: finished waits for patients already in a room, plus elapsed
  // idle time for patients still in the department (avoids survivor bias).
  const waitSoFar = (recs: PatientRecord[]) => {
    const arrived = recs.filter((r) => r.patientClass !== 'Emergency' && r.arrival <= t);
    return mean(arrived.map((r) => (r.roomIn <= t ? r.waitMin : Math.max(0, t - r.arrival - r.activePreMin))));
  };
  const recent = res.records.filter((r) => r.turnoverEnd <= t && r.roomIn >= t - 120 && r.patientClass !== 'Emergency');
  const metrics = detectBottlenecks(recent.length >= 5 ? recent : res.records.filter((r) => r.turnoverEnd <= t));
  const active = metrics.find((m) => m.isActive) ?? null;
  let severity: LiveKpis['bottleneckSeverity'] = 'ok';
  let label = 'Flow stable';
  let detail = 'All stages within target';
  if (prep.waitingForBay >= 2) {
    severity = 'alert';
    label = 'Prep Bay saturated';
    detail = `${prep.waitingForBay} patients waiting for an IV bay`;
  } else if (active) {
    severity = active.score > 1.4 ? 'alert' : 'watch';
    label = STAGE_BOTTLENECK_LABEL[active.stage];
    detail = `P90 ${active.p90.toFixed(1)} min · mean ${active.mean.toFixed(1)} min · target ${active.target} min (last 2 h)`;
  } else if (prep.readyWaiting >= 4) {
    severity = 'watch';
    label = 'Room queue building';
    detail = `${prep.readyWaiting} CT-ready patients waiting`;
  }
  return {
    completed: nonEm.filter((r) => r.scanEnd <= t).length,
    total: nonEm.length,
    emergenciesHandled: res.records.filter((r) => r.patientClass === 'Emergency' && r.scanEnd <= t).length,
    avgWait: waitSoFar(res.records),
    baselineWait: waitSoFar(baseline.records),
    utilization: calculateMachineUtilization(res.records, DAY_START, Math.max(DAY_START + 1, t)),
    bottleneck: active,
    bottleneckLabel: label,
    bottleneckDetail: detail,
    bottleneckSeverity: severity,
  };
}

export interface EmergencyRouteOption {
  machine: MachineId;
  doorToCT: number;
  scanStart: number;
  currentPatientId: string | null;
  currentScanEnd: number | null;
  roomReadyAt: number;
  affected: { patientId: string; delay: number; newRoomIn: number; movedTo: MachineId | null }[];
  avgDelay: number;
  maxDelay: number;
  totalDelay: number;
}

/** What-if analysis for an emergency injected at time t on each CT machine. */
export function previewEmergencyInjection(
  cohort: Cohort,
  config: SimulationConfig,
  injected: InjectedEmergency[],
  base: SimulationResult,
  t: number,
  type: EmergencyType,
): { options: EmergencyRouteOption[]; recommended: MachineId } {
  const options = MACHINE_IDS.map((m): EmergencyRouteOption => {
    const cand = createInjectedEmergency(t, type, m, injected.length, cohort.seed);
    const what = simulateDailyOperations(cohort, 'smart', config, [...injected, cand]);
    const rec = what.records.find((r) => r.patientId === cand.patient.id)!;
    const whatById = new Map(what.records.map((r) => [r.patientId, r]));
    const affected = base.records
      .filter((r) => r.roomIn > t)
      .map((r) => {
        const w = whatById.get(r.patientId)!;
        return { patientId: r.patientId, delay: w.roomIn - r.roomIn, newRoomIn: w.roomIn, movedTo: w.machine !== r.machine ? w.machine : null };
      })
      .filter((x) => x.delay > 0.5)
      .sort((a, b) => b.delay - a.delay);
    const cur = base.records.find((r) => r.machine === m && r.roomIn <= t && t < r.turnoverEnd) ?? null;
    return {
      machine: m,
      doorToCT: rec.doorToCT ?? rec.scanStart - t,
      scanStart: rec.scanStart,
      currentPatientId: cur?.patientId ?? null,
      currentScanEnd: cur ? cur.scanEnd : null,
      roomReadyAt: cur ? cur.turnoverEnd : t,
      affected,
      avgDelay: mean(affected.map((a) => a.delay)),
      maxDelay: affected.length ? affected[0].delay : 0,
      totalDelay: affected.reduce((a, x) => a + x.delay, 0),
    };
  });
  const recommended = [...options].sort((a, b) => a.doorToCT - b.doorToCT || a.totalDelay - b.totalDelay)[0].machine;
  return { options, recommended };
}

export interface TransferMilestone {
  key: string;
  label: string;
  time: number;
}

export function transferMilestones(tr: TransferCase, record: PatientRecord | undefined, etaSync: boolean): TransferMilestone[] {
  const ms: TransferMilestone[] = [
    { key: 'request', label: etaSync ? 'Referral accepted · clinical data received' : 'Referral phoned in', time: tr.requestTime },
    { key: 'depart', label: 'Ambulance departed', time: tr.departureTime },
  ];
  if (etaSync) ms.push({ key: 'notify', label: 'CT team notified (T-20)', time: Math.max(tr.departureTime, tr.actualArrival - TRANSFER_NOTIFY_LEAD_MIN) });
  ms.push({ key: 'arrive', label: 'Arrived at hospital', time: tr.actualArrival });
  if (record) {
    ms.push({ key: 'ready', label: 'CT-ready', time: record.prepEnd });
    ms.push({ key: 'scan', label: 'Scan started', time: record.scanStart });
  }
  return ms;
}
