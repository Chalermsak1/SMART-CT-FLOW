import { PowerOff, RotateCcw } from 'lucide-react';
import { useId, useState } from 'react';
import { ApiError, api, newIdempotencyKey } from '../../api/client';
import type { MachineSnapshot } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { Button } from '../layout/primitives';

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');
const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40';

/**
 * Radiologic technologist / admin: report scanner downtime or bring it back. The server never moves patients by
 * itself: it proposes a re-plan that still needs approval. The machine row version guards against double updates.
 */
export function MachineStatusControl({ m }: { m: Pick<MachineSnapshot, 'id' | 'status' | 'row_version'> }) {
  const be = useBackend();
  const toast = useToast();
  const ids = { reason: useId(), minutes: useId(), kind: useId() };
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [minutes, setMinutes] = useState(30);
  const [kind, setKind] = useState<'down' | 'maintenance'>('down');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!be.can('machines:write')) return null;
  const down = m.status !== 'available';

  const send = async (status: 'available' | 'down' | 'maintenance') => {
    setBusy(true);
    setErr(null);
    try {
      const body = status === 'available' ? { status, expected_row_version: m.row_version } : { status, reason: reason.trim(), expected_minutes: minutes, expected_row_version: m.row_version };
      const res = await api.setMachineStatus(m.id, body, newIdempotencyKey());
      const plan = res.proposed_plan ? `Re-plan v${res.proposed_plan.version} awaiting approval — no patient moves until it is approved.` : 'No waiting patients needed re-planning.';
      toast.push({ tone: status === 'available' ? 'success' : 'warning', title: status === 'available' ? `${m.id} back in service` : `${m.id} marked ${status}`, message: plan });
      setOpen(false);
      setReason('');
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  if (down)
    return (
      <div className="mt-3">
        <Button size="sm" variant="secondary" icon={RotateCcw} onClick={() => void send('available')} disabled={busy} ariaLabel={`Mark ${m.id} available`}>
          Mark available
        </Button>
        {err && <p className="mt-1.5 text-[12px] font-medium text-red-700">{err}</p>}
      </div>
    );

  return (
    <div className="mt-3">
      {!open ? (
        <Button size="sm" variant="ghost" icon={PowerOff} onClick={() => setOpen(true)} ariaLabel={`Report downtime for ${m.id}`}>
          Report downtime
        </Button>
      ) : (
        <form
          className="rounded-xl bg-canvas p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim()) void send(kind);
          }}
        >
          <div className="grid gap-2 sm:grid-cols-3">
            <div className="sm:col-span-3">
              <label htmlFor={ids.reason} className="text-[11.5px] font-medium text-ink">
                Reason
              </label>
              <input id={ids.reason} className={field} value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} placeholder="e.g. tube cooling, injector fault" />
            </div>
            <div>
              <label htmlFor={ids.kind} className="text-[11.5px] font-medium text-ink">
                Type
              </label>
              <select id={ids.kind} className={field} value={kind} onChange={(e) => setKind(e.target.value as 'down' | 'maintenance')}>
                <option value="down">Breakdown</option>
                <option value="maintenance">Planned maintenance</option>
              </select>
            </div>
            <div>
              <label htmlFor={ids.minutes} className="text-[11.5px] font-medium text-ink">
                Expected duration
              </label>
              <select id={ids.minutes} className={field} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
                {[15, 30, 45, 60, 90, 120].map((v) => (
                  <option key={v} value={v}>
                    {v} min
                  </option>
                ))}
              </select>
            </div>
            <div className="flex items-end justify-end gap-1.5">
              <Button size="sm" variant="ghost" onClick={() => setOpen(false)} disabled={busy}>
                Cancel
              </Button>
              <Button size="sm" variant="danger" type="submit" disabled={busy || !reason.trim()} ariaLabel={`Mark ${m.id} ${kind === 'down' ? 'down' : 'in maintenance'}`}>
                Mark down
              </Button>
            </div>
          </div>
          <p className="mt-2 text-[11px] text-muted">An active scan is never interrupted; waiting patients are re-planned only after approval.</p>
          {err && <p className="mt-1.5 text-[12px] font-medium text-red-700">{err}</p>}
        </form>
      )}
    </div>
  );
}
