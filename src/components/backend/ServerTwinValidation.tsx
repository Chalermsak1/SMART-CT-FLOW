import { Loader, Server } from 'lucide-react';
import { useEffect, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { SimulateResponse } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { cn, fixed } from '../../lib/format';
import type { SimulationConfig } from '../../types';
import { Card, CardHeader } from '../layout/primitives';

const ROWS: { key: string; label: string; unit: string; lowerIsBetter: boolean; pct?: boolean }[] = [
  { key: 'avg_wait_min', label: 'Average wait', unit: 'min', lowerIsBetter: true },
  { key: 'p90_wait_min', label: 'P90 wait', unit: 'min', lowerIsBetter: true },
  { key: 'avg_door_to_ct_min', label: 'Emergency door-to-CT', unit: 'min', lowerIsBetter: true },
  { key: 'transfer_arrival_to_ct_min', label: 'Transfer arrival-to-CT', unit: 'min', lowerIsBetter: true },
  { key: 'operating_hours', label: 'Operating hours', unit: 'h', lowerIsBetter: true },
  { key: 'overtime_min', label: 'Overtime', unit: 'min', lowerIsBetter: true },
  { key: 'throughput_per_hour', label: 'Throughput', unit: '/h', lowerIsBetter: false },
  { key: 'avg_utilization', label: 'Avg utilization', unit: '%', lowerIsBetter: false, pct: true },
];

/** Re-runs the twin configuration through the server's independent Python DES (POST /analytics/simulate). */
export function ServerTwinValidation({ config }: { config: SimulationConfig }) {
  const be = useBackend();
  const [res, setRes] = useState<{ key: string; data: SimulateResponse } | null>(null);
  const [err, setErr] = useState<{ key: string; msg: string } | null>(null);
  const enabled = be.mode === 'backend' && be.can('analytics:run');
  const key = JSON.stringify(config);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const id = window.setTimeout(() => {
      api
        .simulate({ n_patients: config.dailyPatients, emergencies: config.emergencyPerDay, prep_bay: config.prepBay, lane_splitting: config.laneSplitting, eta_sync: config.etaSync, seed: config.seed })
        .then(
          (data) => !cancelled && setRes({ key, data }),
          (e) => !cancelled && setErr({ key, msg: e instanceof ApiError ? e.message : 'Simulation failed' }),
        );
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, key]);

  if (!enabled) return null;
  const data = res?.key === key ? res.data : null;
  const error = err?.key === key ? err.msg : null;
  return (
    <Card className="p-5">
      <CardHeader
        icon={Server}
        tone="neutral"
        title="Server validation"
        thai="ตรวจสอบด้วยเซิร์ฟเวอร์"
        subtitle="Same settings re-run in the backend's independent Python discrete-event engine (its own synthetic cohort). Expect the same direction, not identical numbers."
        right={!data && !error && <Loader className="h-4 w-4 animate-spin text-muted" aria-label="Running" />}
      />
      {error && <p className="mt-3 rounded-xl bg-red-50 px-3 py-2 text-[12.5px] text-red-800">{error}</p>}
      {data && (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[520px] text-[12.5px]">
            <thead>
              <tr className="text-left text-[11px] text-muted">
                <th className="py-1.5 font-medium">Metric</th>
                <th className="py-1.5 text-right font-medium">Traditional</th>
                <th className="py-1.5 text-right font-medium">Smart CT Flow</th>
                <th className="py-1.5 text-right font-medium">Change</th>
              </tr>
            </thead>
            <tbody className="num">
              {ROWS.map((r) => {
                const a = data.traditional.metrics[r.key] as number | null | undefined;
                const b = data.smart.metrics[r.key] as number | null | undefined;
                if (a == null || b == null) return null;
                const f = (v: number) => (r.pct ? `${fixed(v * 100, 0)}%` : `${fixed(v)} ${r.unit}`);
                const better = r.lowerIsBetter ? b < a : b > a;
                const ch = a !== 0 ? ((b - a) / Math.abs(a)) * 100 : 0;
                return (
                  <tr key={r.key} className="border-t border-black/[0.05]">
                    <td className="py-1.5 font-sans text-ink-2">{r.label}</td>
                    <td className="py-1.5 text-right text-ink-2">{f(a)}</td>
                    <td className="py-1.5 text-right font-semibold text-ink">{f(b)}</td>
                    <td className={cn('py-1.5 text-right font-semibold', Math.abs(b - a) < 1e-9 ? 'text-muted' : better ? 'text-success' : 'text-warning')}>{a === b ? '—' : `${ch > 0 ? '+' : ''}${fixed(ch, 0)}%`}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-2 font-mono text-[10.5px] text-subtle">
            cohort fingerprint {data.fingerprint} · {data.smart.metrics.served as number} served (smart) · {data.traditional.unserved.length + data.smart.unserved.length} unserved total
          </p>
        </div>
      )}
    </Card>
  );
}
