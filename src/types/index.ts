// ─────────────────────────────────────────────────────────────────────────────
// Smart CT Flow — domain types
// All data described by these types is SYNTHETIC and generated client-side.
// Time values are "simulated hospital minutes since 00:00" unless noted.
// ─────────────────────────────────────────────────────────────────────────────

export type MachineId = 'CT-1' | 'CT-2';
export type ScenarioId = 'traditional' | 'smart';
export type ProtocolId = 'brain' | 'chest' | 'abdomen' | 'cta' | 'stroke' | 'trauma';
export type ElectiveProtocolId = 'brain' | 'chest' | 'abdomen' | 'cta';
export type Mobility = 'ambulatory' | 'wheelchair' | 'stretcher' | 'icu';
export type PatientClass = 'OPD' | 'IPD' | 'ICU' | 'Emergency' | 'Transfer';
export type StageId = 'prescan' | 'prep' | 'positioning' | 'scan' | 'turnover';
export type EmergencyType = 'Code Stroke' | 'Trauma';

export interface CTProtocol {
  id: ProtocolId;
  name: string;
  shortName: string;
  /** Expected table time (scouts + acquisition + recon check), minutes. */
  baseScanMin: number;
  /** Share of patients on this protocol that receive IV contrast (cohort generation). */
  contrastRate: number;
  /** Share of elective cohort that uses this protocol. */
  mixWeight: number;
  /** Body region (needs full gown) vs head (minimal metal removal). */
  bodyRegion: boolean;
  emergencyOnly?: boolean;
}

export interface CTMachine {
  id: MachineId;
  name: string;
  lane: string;
  thaiLane: string;
  description: string;
  acceptsOverflowFrom: MachineId;
}

export interface OperationalStage {
  id: StageId;
  label: string;
  thaiLabel: string;
  short: string;
  /** Operational target for the stage duration, minutes (used for bottleneck flags). */
  targetMin: number;
  description: string;
}

/** Intrinsic, per-patient sampled durations. Identical across scenarios. */
export interface IntrinsicDurations {
  checkIn: number;        // registration + safety screening (ED triage for emergencies)
  registrationManual: number; // manual transfer paperwork / phone coordination (transfers only)
  lab: number;            // point-of-care eGFR turnaround (0 when not required)
  gown: number;           // changing + metal removal
  iv: number;             // IV cannulation time (0 when not required)
  positioning: number;    // transfer onto table, mobility assistance, isolation PPE
  contrastSetup: number;  // injector connection, test bolus, post-injection check
  scan: number;           // actual CT acquisition (table time)
  turnover: number;       // patient exit + cleaning (+ enhanced clean for isolation)
}

export interface Patient {
  id: string;                // anonymised synthetic ID, e.g. PX-4K7Q
  seq: number;
  patientClass: PatientClass;
  protocol: ProtocolId;
  contrast: boolean;
  mobility: Mobility;
  isolation: boolean;
  age: number;
  existingLine: boolean;     // IV line already in situ (ward / ICU / referring hospital)
  needsIV: boolean;          // contrast && no existing line
  needsEGFR: boolean;        // renal-function check required before contrast
  egfr: number | null;       // synthetic eGFR (mL/min/1.73m²) when relevant
  metalRemoval: boolean;
  lane: MachineId;           // home lane by protocol / mobility
  ct1Eligible: boolean;      // can be scanned in the fast-track room
  bookingOrder: number;
  punctuality: number;       // minutes vs instructed arrival (negative = early)
  durations: IntrinsicDurations;
  transferId?: string;
  emergencyId?: string;
}

export interface QueueEntry {
  patientId: string;
  kind: 'scheduled' | 'transfer' | 'emergency';
  plannedMachine: MachineId | null;
  appointment: number | null;
  instructedArrival: number | null;
  plannedDuration: number;
}

export interface Point { x: number; y: number }

export interface TrafficEvent {
  atProgress: number;   // 0..1 along route where congestion starts
  delayMin: number;     // extra minutes lost in the congested stretch
  label: string;
}

export interface TransferCase {
  id: string;
  patientId: string;
  sourceHospital: string;
  sourceCode: string;
  distanceKm: number;
  departureTime: number;
  /** When the referral is accepted and shared with the receiving hospital. */
  requestTime: number;
  baseSpeedKmPerMin: number;
  trafficEvents: TrafficEvent[];
  route: Point[];
  priority: 'Urgent' | 'Semi-urgent';
  diagnosis: string;
  clinical: {
    egfr: number | null;
    ivInSitu: string;
    allergy: string;
    vitals: string;
    weightKg: number;
    priorImaging: string;
  };
  actualArrival: number;
}

export type TransferStatus =
  | 'Awaiting Departure'
  | 'En Route'
  | 'Traffic Delay'
  | 'Arriving'
  | 'Arrived'
  | 'In CT'
  | 'Completed';

export interface ArrivalPrediction {
  eta: number;
  lower: number;
  upper: number;
  /** ± half-width in minutes for display. */
  uncertainty: number;
  basis: string;
}

export interface CTReadyPrediction {
  ctReady: number;
  lower: number;
  upper: number;
  handoverMin: number;
  basis: string;
}

export interface AmbulanceState {
  transferId: string;
  status: TransferStatus;
  progress: number;
  position: Point;
  remainingKm: number;
  speedKmh: number;
  inTraffic: boolean;
  delayAccruedMin: number;
  prediction: ArrivalPrediction;
}

export interface EmergencyCase {
  id: string;
  patientId: string;
  type: EmergencyType;
  arrivalTime: number;
  /** EMS pre-alert lead time (0 = walk-in / in-hospital, no pre-alert). */
  preAlertLeadMin: number;
  knownAt: number;
  injected: boolean;
  /** Human-approved CT machine (injected cases); generated cases are routed with modelled approval. */
  assignedMachine?: MachineId;
  approvedAt?: number;
}

export interface InjectedEmergency {
  emergency: EmergencyCase;
  patient: Patient;
}

export interface SimulationConfig {
  dailyPatients: number;
  prepBay: boolean;
  laneSplitting: boolean;
  etaSync: boolean;
  emergencyPerDay: number;
  seed: number;
}

export interface Cohort {
  seed: number;
  patients: Patient[];
  emergencies: EmergencyCase[];
  transfers: TransferCase[];
  fingerprint: string;
}

export interface SchedulePlan {
  entries: QueueEntry[];
  /** Planned reserved capacity (emergency buffers, transfer auto-buffers). */
  buffers: ReservationWindow[];
}

export interface PatientRecord {
  patientId: string;
  patientClass: PatientClass;
  protocol: ProtocolId;
  contrast: boolean;
  mobility: Mobility;
  isolation: boolean;
  needsIV: boolean;
  needsEGFR: boolean;
  plannedMachine: MachineId | null;
  machine: MachineId;
  rerouted: boolean;
  appointment: number | null;
  instructedArrival: number | null;
  knownAt: number;
  arrival: number;
  /** End of check-in / registration (before eGFR lab). */
  checkInEnd: number;
  /** End of pre-scan stage (check-in + lab). */
  checkEnd: number;
  /** End of changing / metal removal. */
  gownEnd: number;
  prepStart: number;
  prepEnd: number;
  bay: number | null;
  roomIn: number;
  scanStart: number;
  scanEnd: number;
  turnoverEnd: number;
  inRoomPrepMin: number;
  activePreMin: number;
  waitMin: number;
  doorToCT: number | null;
  emergencyId?: string;
  transferId?: string;
}

export type SegmentKind = 'inroom-prep' | 'positioning' | 'scan' | 'turnover';

export interface MachineSegment {
  machine: MachineId;
  patientId: string;
  kind: SegmentKind;
  start: number;
  end: number;
  patientClass: PatientClass;
}

export interface PrepSegment {
  bay: number;
  patientId: string;
  start: number;
  end: number;
}

export interface ReservationWindow {
  machine: MachineId;
  start: number;
  end: number;
  kind: 'emergency-buffer' | 'transfer-buffer' | 'emergency-hold' | 'transfer-hold';
  label: string;
  planned: boolean;
}

export type SimEventType =
  | 'arrival'
  | 'prep'
  | 'ready'
  | 'room-in'
  | 'scan-end'
  | 'reroute'
  | 'emergency'
  | 'transfer'
  | 'hold'
  | 'system';

export interface SimEvent {
  time: number;
  recordedTime?: number;
  type: SimEventType;
  severity: 'info' | 'success' | 'warning' | 'critical';
  message: string;
  machine?: MachineId;
  patientId?: string;
}

export interface BottleneckMetric {
  stage: StageId | 'queue';
  label: string;
  mean: number;
  median: number;
  p90: number;
  share: number;
  target: number;
  score: number;
  isBottleneck: boolean;
  isActive: boolean;
  count: number;
}

export interface ScenarioKpis {
  totalPatients: number;
  avgWait: number;
  medianWait: number;
  p90Wait: number;
  operatingHours: number;
  firstStart: number;
  dayEnd: number;
  emergencyDoorToCT: number | null;
  emergencyDoorToCTP90: number | null;
  throughputCapacity: number;
  completedWithinHours: number;
  utilization: Record<MachineId, number>;
  machineCounts: Record<MachineId, number>;
  reroutedCount: number;
  overtimeMin: number;
  avgRoomTime: number;
  avgScanTime: number;
}

export interface TransferOutcome {
  transferId: string;
  patientId: string;
  arrival: number;
  ctReady: number;
  roomIn: number;
  arrivalToCT: number;
}

export interface SimulationResult {
  scenario: ScenarioId;
  config: SimulationConfig;
  cohortFingerprint: string;
  plan: QueueEntry[];
  records: PatientRecord[];
  segments: MachineSegment[];
  prepSegments: PrepSegment[];
  reservations: ReservationWindow[];
  events: SimEvent[];
  emergencies: EmergencyCase[];
  transfers: TransferOutcome[];
  kpis: ScenarioKpis;
}

export interface KpiDelta {
  key: string;
  label: string;
  unit: string;
  traditional: number | null;
  smart: number | null;
  better: 'lower' | 'higher';
  improvementPct: number | null;
}

export interface ComparisonResult {
  traditional: SimulationResult;
  smart: SimulationResult;
  identicalInputs: boolean;
  deltas: KpiDelta[];
}

export interface PredictionInput {
  protocol: ElectiveProtocolId;
  contrast: boolean;
  mobility: Mobility;
  isolation: boolean;
  /** Whether IV cannulation happens outside the room (prep bay). */
  prepBay: boolean;
}

export interface PredictionItem {
  key: string;
  label: string;
  minutes: number;
  note: string;
}

export interface PredictionBreakdown {
  input: PredictionInput;
  items: PredictionItem[];
  baseProtocolMin: number;
  contrastImpactMin: number;
  mobilityImpactMin: number;
  isolationImpactMin: number;
  positioningMin: number;
  turnoverMin: number;
  inRoomIVMin: number;
  scanOnlyMin: number;
  totalRoomMin: number;
  fixedSlotMin: number;
  deltaVsSlot: number;
  rangeLow: number;
  rangeHigh: number;
}

export interface Insight {
  id: string;
  title: string;
  category: 'IV Preparation' | 'ICU Positioning' | 'CT Workload' | 'Transfer ETA' | 'Emergency';
  severity: 'high' | 'medium' | 'low';
  issue: string;
  metric: string;
  metricLabel: string;
  impact: string;
  intervention: string;
}
