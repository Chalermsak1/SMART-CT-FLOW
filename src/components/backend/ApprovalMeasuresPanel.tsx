import { ClipboardCheck } from 'lucide-react';
import { useEffect, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { ApprovalMeasures } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useT } from '../../i18n';
import type { MessageKey } from '../../i18n';
import { Card, CardHeader } from '../layout/primitives';

const MIN_N = 5;
const KIND: Record<string, MessageKey> = {
  baseline: 'am.kind.baseline', reoptimize: 'appr.kind.reoptimize', emergency: 'appr.kind.emergency', transfer: 'appr.kind.transfer',
  rollback: 'appr.kind.rollback', downtime: 'appr.kind.downtime', duration: 'am.kind.duration', eta: 'am.kind.eta',
  eta_update: 'am.kind.eta', arrived: 'am.kind.arrived', departed: 'am.kind.departed', traffic_delay: 'am.kind.traffic', gps: 'am.kind.gps',
};
const ROLE: Record<string, MessageKey> = {
  radiologist: 'am.role.radiologist', radiologic_technologist: 'am.role.radiologic_technologist', admin: 'am.role.admin',
};
const COLS: MessageKey[] = ['am.col.proposed', 'am.col.approved', 'am.col.rejected', 'am.col.expired', 'am.col.waiting'];
const round = (x: number | null) => (x == null ? '—' : String(Math.round(x)));

/** A-06: today's proposals and what was decided, and how long emergency routings waited. Counts only: no patient appears here. */
export function ApprovalMeasuresPanel() {
  const be = useBackend();
  if (!be.can('analytics:run')) return null;
  return <Measures />;
}

function Measures() {
  const { t } = useT();
  const [m, setM] = useState<ApprovalMeasures | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    api.approvalMeasures().then((r) => !cancelled && setM(r), (e) => !cancelled && setErr(e instanceof ApiError ? e.message : String(e)));
    return () => {
      cancelled = true;
    };
  }, []);

  const w = m?.emergency_wait;
  const waitLine = !w
    ? ''
    : w.n === 0
      ? t('am.waitNone')
      : w.n < MIN_N || w.median_min == null
        ? t('am.waitFew', { max: round(w.max_min), n: w.n })
        : t('am.wait', { median: round(w.median_min), max: round(w.max_min), n: w.n });

  return (
    <Card className="p-5" aria-label={t('am.title')}>
      <CardHeader icon={ClipboardCheck} tone="primary" title={t('am.title')} subtitle={t('am.subtitle')} />
      {err && (
        <p role="alert" className="mt-3 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
      {m && w && (
        <div className="mt-3 grid gap-4 text-[12.5px] text-ink md:grid-cols-2">
          <div className="space-y-1">
            <p>{waitLine}</p>
            <p>{t('am.over', { limit: w.limit_min, over: w.over_limit, esc: m.escalations })}</p>
            <p>{m.waiting_now.n ? t('am.waitingNow', { n: m.waiting_now.n, longest: round(m.waiting_now.longest_min) }) : t('am.noneWaiting')}</p>
            <p>{t('am.overrides', { proposed: m.overrides.proposed, approved: m.overrides.approved })}</p>
            <p>{t('am.quick', { s: m.quick_approvals.within_seconds, quick: m.quick_approvals.quick, approved: m.quick_approvals.approved })}</p>
            <div className="pt-1">
              <p className="font-medium">{t('am.byRole')}</p>
              <ul className="mt-0.5 text-ink-2">
                {Object.entries(m.decisions_by_role).map(([role, d]) => (
                  <li key={role}>{t('am.role', { role: ROLE[role] ? t(ROLE[role]) : role, approved: d.approved, rejected: d.rejected, rolled: d.rolled_back })}</li>
                ))}
              </ul>
            </div>
          </div>
          <table className="num w-full self-start text-left text-[12px]">
            <caption className="sr-only">{t('am.caption')}</caption>
            <thead className="text-muted">
              <tr>
                <th scope="col" className="py-1 pr-2 font-medium">
                  {t('am.col.kind')}
                </th>
                {COLS.map((c) => (
                  <th key={c} scope="col" className="px-1 py-1 text-right font-medium">
                    {t(c)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Object.entries(m.by_kind).map(([kind, o]) => (
                <tr key={kind} className="border-t border-black/[0.06]">
                  <th scope="row" className="py-1 pr-2 font-medium text-ink">
                    {KIND[kind] ? t(KIND[kind]) : kind.replace(/_/g, ' ')}
                  </th>
                  {[o.proposed, o.approved + o.rolled_back, o.rejected, o.expired, o.waiting].map((v, i) => (
                    <td key={COLS[i]} className="px-1 py-1 text-right">
                      {v}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-3 text-[11.5px] text-muted">{t('am.note')}</p>
    </Card>
  );
}
