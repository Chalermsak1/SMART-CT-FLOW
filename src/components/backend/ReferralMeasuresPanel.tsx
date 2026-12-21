import { Gauge } from 'lucide-react';
import { useEffect, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { FactKey, MeasureStat, ReferralMeasures } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useT } from '../../i18n';
import type { MessageKey } from '../../i18n';
import { Card, CardHeader } from '../layout/primitives';
import { factLabel } from './caseFormat';

const MIN_N = 5;
const KEYS: FactKey[] = ['prev_contrast_reaction', 'kidney_risk', 'egfr', 'iv_line', 'weight', 'outside_imaging'];

/** Today's referral and pre-alert measures, in sentences with their n. Counts only: no patient appears here. */
export function ReferralMeasuresPanel() {
  const be = useBackend();
  if (!be.can('analytics:run')) return null;
  return <Measures />;
}

function Measures() {
  const { t } = useT();
  const [m, setM] = useState<ReferralMeasures | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    api.referralMeasures().then((r) => !cancelled && setM(r), (e) => !cancelled && setErr(e instanceof ApiError ? e.message : String(e)));
    return () => {
      cancelled = true;
    };
  }, []);

  const stat = (key: MessageKey, s: MeasureStat) =>
    s.n < MIN_N || s.median_min == null ? t('meas.few', { label: t(key), n: s.n }) : t('meas.stat', { label: t(key), median: Math.round(s.median_min), n: s.n });

  return (
    <Card className="p-5" aria-label={t('meas.title')}>
      <CardHeader icon={Gauge} tone="primary" title={t('meas.title')} subtitle={t('meas.subtitle')} />
      {err && (
        <p role="alert" className="mt-3 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
      {m && (
        <div className="mt-3 grid gap-4 text-[12.5px] text-ink md:grid-cols-2">
          <ul className="space-y-1">
            <li>{stat('meas.acceptArrive', m.acceptance_to_arrival)}</li>
            <li>{stat('meas.noticeTransfer', m.notice_before_arrival.transfers)}</li>
            <li>{stat('meas.noticePrealert', m.notice_before_arrival.prealerts)}</li>
            <li>{stat('meas.d2ctEm', m.door_to_ct.emergencies)}</li>
            <li>{stat('meas.d2ctTr', m.door_to_ct.transfers)}</li>
          </ul>
          <div className="space-y-2">
            <div>
              <p className="font-medium">{t('meas.missing', { n: m.missing_on_arrival.arrived })}</p>
              <ul className="mt-1 grid grid-cols-1 gap-x-4 text-ink-2 sm:grid-cols-2">
                {KEYS.map((k) => (
                  <li key={k}>{t('meas.missingItem', { label: factLabel(t, k), count: m.missing_on_arrival.by_key[k] ?? 0 })}</li>
                ))}
              </ul>
            </div>
            <p>{t('meas.differed', { n: m.reported_then_differed })}</p>
            <p>{t('meas.outside', { use: m.outside_imaging.use, repeat: m.outside_imaging.repeat })}</p>
            <p>{t('meas.overrides', { plans: m.overrides.plans_rejected, forced: m.overrides.emergency_forced_room })}</p>
          </div>
        </div>
      )}
      <p className="mt-3 text-[11.5px] text-muted">{t('meas.note')}</p>
    </Card>
  );
}
