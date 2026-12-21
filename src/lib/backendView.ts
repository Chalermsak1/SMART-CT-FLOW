// Small, pure helpers that translate backend payloads into the existing UI vocabulary.
import { useEffect, useState } from 'react';
import type { ApiCategory, ApiEmergencyType, ExamBrief, OpEvent, Snapshot } from '../api/types';
import type { PatientClass, SimEvent } from '../types';

export const CATEGORY_CLASS: Record<ApiCategory, PatientClass> = { OPD: 'OPD', IPD: 'IPD', ICU: 'ICU', ER: 'Emergency', TRANSFER: 'Transfer' };

export const EMERGENCY_LABEL: Record<ApiEmergencyType, string> = {
  stroke: 'Code Stroke',
  trauma: 'Trauma',
  pulmonary_embolism: 'Pulmonary embolism',
  acute_abdomen: 'Acute abdomen',
};

export const LANE_LABEL = { fast_track: 'Fast-Track lane', complex: 'Complex lane' } as const;

export const PROTOCOL_SHORT: Record<string, string> = { brain: 'Brain', chest: 'Chest', abdomen: 'Abd/Pelvis', cta: 'CTA' };

export const BACKEND_SPEEDS = [
  { label: '1×', speed: 1 },
  { label: '10×', speed: 10 },
  { label: '60×', speed: 60 },
  { label: '300×', speed: 300 },
];

export const examLabel = (e: Pick<ExamBrief, 'protocol' | 'contrast'>) => `${PROTOCOL_SHORT[e.protocol] ?? e.protocol}${e.contrast ? ' +C' : ' NC'}`;

const SEVERITY = (e: OpEvent): SimEvent['severity'] => {
  if (e.kind.startsWith('emergency.') || e.kind === 'machine.down') return 'critical';
  if (e.kind.includes('traffic') || e.kind.includes('delayed') || e.kind.includes('rejected') || e.kind.includes('incomplete') || e.kind === 'machine.downtime') return 'warning';
  if (e.kind === 'schedule.approved' || e.kind === 'queue.scan_complete' || e.kind === 'machine.restored' || e.kind === 'transfer.ct_ready') return 'success';
  return 'info';
};

const TYPE = (e: OpEvent): SimEvent['type'] => {
  if (e.category === 'emergency' || e.kind.startsWith('emergency')) return 'emergency';
  if (e.category === 'transfer' || e.kind.startsWith('transfer')) return 'transfer';
  if (e.kind === 'queue.room_in') return 'room-in';
  if (e.kind === 'queue.scan_complete') return 'scan-end';
  if (e.kind.startsWith('prep')) return 'prep';
  if (e.kind === 'queue.lane_assist' || e.kind.startsWith('schedule.')) return 'reroute';
  if (e.kind.startsWith('machine.')) return 'hold';
  if (e.category === 'queue') return 'arrival';
  return 'system';
};

/** Operational events (newest first from the API) → the existing EventLog's oldest-first SimEvent list. */
export function toSimEvents(events: OpEvent[]): SimEvent[] {
  return [...events]
    .sort((a, b) => a.minute - b.minute || a.id - b.id)
    .map((e) => ({
      time: e.minute,
      recordedTime: e.recorded_minute !== undefined && Math.abs(e.recorded_minute - e.minute) >= 1 ? e.recorded_minute : undefined,
      type: TYPE(e),
      severity: SEVERITY(e),
      message: e.message,
      machine: (e.machine_id ?? undefined) as SimEvent['machine'],
    }));
}

/**
 * Simulated minute, interpolated between server snapshots so countdowns move smoothly.
 * Never runs more than 3 real seconds ahead of the last snapshot.
 */
export function useSimMinute(snapshot: Snapshot | null, receivedAt: number): number {
  const [now, setNow] = useState(() => performance.now());
  const running = !!snapshot?.clock.running;
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => setNow(performance.now()), 250);
    return () => window.clearInterval(id);
  }, [running]);
  if (!snapshot) return 0;
  if (!running) return snapshot.clock.minute;
  const elapsed = Math.min(3, Math.max(0, (now - receivedAt) / 1000));
  return snapshot.clock.minute + (elapsed * snapshot.clock.speed) / 60;
}

export const PATIENT_AUDIENCES = new Set(['opd', 'ipd']);
/** Transfer arrival shifts smaller than this (minutes) stay in the notification bell without popping up a toast. */
export const ETA_TOAST_MIN_SHIFT = 10;

export function notificationSubjectKey(n: { kind?: string; transfer_id?: number | null; exam_id?: number | null; title?: string; body?: string; payload?: Record<string, unknown> }): string {
  const subj = typeof n.payload?.subject_key === 'string' ? n.payload.subject_key : null;
  if (subj) return `${n.kind ?? ''}:${subj}`;
  return `${n.kind ?? ''}:${n.transfer_id ?? n.exam_id ?? ''}:${n.title ?? ''}`;
}

/** Pop-up toasts are for staff action: staff-facing warnings and anything critical. Patient-facing messages
 * (OPD/IPD appointment updates) and small transfer ETA changes stay in the notification list so they do not
 * bury operational alerts. */
export function shouldToast(n: { severity: string; audience: string; kind?: string; payload?: Record<string, unknown> }): boolean {
  if (n.kind === 'transfer.eta_changed') {
    const shift = typeof n.payload?.shift_min === 'number' ? Math.abs(n.payload.shift_min) : null;
    if (shift !== null && shift < ETA_TOAST_MIN_SHIFT) return false;
  }
  return n.severity === 'critical' || (n.severity === 'warning' && !PATIENT_AUDIENCES.has(n.audience));
}
