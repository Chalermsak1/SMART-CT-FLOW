import type { Channel, FactKey, FactValue } from '../../api/types';
import type { MessageKey } from '../../i18n';

type T = (key: MessageKey, vars?: Record<string, string | number>) => string;

/** "14:10" from a local ISO time ("2026-12-20T14:10:00+07:00"); "—" when there is none. */
export const hhmm = (iso: string | null | undefined) => (iso ? iso.slice(11, 16) : '—');

/** "14:10" from minutes since midnight of the service day. */
export const clockOf = (min: number | null | undefined) => {
  if (min == null) return '—';
  const m = Math.floor(min + 1e-6);
  return `${String(Math.floor(m / 60) % 24).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;
};

/** A scan's name from the server's protocol code, as the transfer form names it; an unknown code is shown as given. */
const PROTOCOL_NAMES: Record<string, string> = {
  brain: 'CT brain',
  chest: 'CT chest',
  abdomen: 'CT abdomen / pelvis',
  cta: 'CT angiography',
};
export const protocolName = (code: string | null | undefined) => (code ? (PROTOCOL_NAMES[code] ?? code) : null);

export const channelLabel = (t: T, c: Channel | string | null) => (c ? t(`ch.${c}` as MessageKey) : '—');
export const factLabel = (t: T, k: FactKey) => t(`fact.${k}` as MessageKey);

/** A fact's value in words. Never turns a missing answer into "No": callers show the state chip for that. */
export function valueText(t: T, key: FactKey, v: FactValue | null): string | null {
  if (v == null) return null;
  if (v === 'yes') return t('val.yes');
  if (v === 'no') return t('val.no');
  if (v === 'unknown') return t('val.unknown');
  if (typeof v !== 'object') return String(v);
  if ('kg' in v) return t('val.kg', { kg: v.kg });
  if ('value' in v) return v.test_date ? `${v.value} · ${v.test_date}` : String(v.value);
  if ('none' in v) return t('val.none');
  if ('text' in v) return v.text;
  return key;
}
