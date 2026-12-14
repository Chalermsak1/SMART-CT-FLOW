import type { Mobility, PatientClass } from '../types';

export const cn = (...xs: (string | false | null | undefined)[]) => xs.filter(Boolean).join(' ');

/** "HH:MM" from simulated minutes. */
export const clock = (min: number) => {
  const m = Math.floor(min + 1e-6);
  const h = Math.floor(m / 60) % 24;
  return `${String(h).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
};

/** "HH:MM:SS" from simulated minutes. */
export const clockSec = (min: number) => {
  const total = Math.floor(min * 60 + 1e-6);
  const h = Math.floor(total / 3600) % 24;
  const m = Math.floor(total / 60) % 60;
  const s = total % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
};

/** Countdown "MM:SS" (or "H:MM:SS") from a duration in minutes. */
export const countdown = (min: number) => {
  const total = Math.max(0, Math.ceil(min * 60 - 1e-6));
  const h = Math.floor(total / 3600);
  const m = Math.floor(total / 60) % 60;
  const s = total % 60;
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
};

export const fixed = (v: number | null | undefined, d = 1) => (v === null || v === undefined || !Number.isFinite(v) ? '—' : v.toFixed(d));
export const pct = (v: number, d = 0) => `${(v * 100).toFixed(d)}%`;

export const MOBILITY_LABEL: Record<Mobility, string> = {
  ambulatory: 'Walk-in',
  wheelchair: 'Wheelchair',
  stretcher: 'Stretcher',
  icu: 'ICU bed',
};

export const CLASS_TONE: Record<PatientClass, string> = {
  OPD: 'bg-sky-50 text-sky-700 ring-sky-600/15',
  IPD: 'bg-indigo-50 text-indigo-700 ring-indigo-600/15',
  ICU: 'bg-fuchsia-50 text-fuchsia-700 ring-fuchsia-600/15',
  Emergency: 'bg-red-50 text-red-700 ring-red-600/20',
  Transfer: 'bg-cyan-50 text-cyan-800 ring-cyan-700/15',
};

/** Next deterministic seed (Park–Miller LCG), kept in a readable range. */
export const nextSeed = (seed: number) => 10_000 + ((seed * 48271) % 2147483647) % 90_000;
