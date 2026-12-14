import { History, RotateCcw } from 'lucide-react';
import { useEffect, useId, useState } from 'react';
import { ApiError, api, newIdempotencyKey } from '../../api/client';
import type { PlanSummary } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { cn } from '../../lib/format';
import { Badge, Button } from '../layout/primitives';
import type { Tone } from '../layout/primitives';

const STATUS_TONE: Record<PlanSummary['status'], Tone> = {
  active: 'success',
  proposed: 'warning',
  superseded: 'neutral',
  rejected: 'neutral',
  expired: 'neutral',
};

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');
const hhmm = (iso: string | null) => (iso ? iso.slice(11, 16) : '—');

/** Today's schedule versions, newest first. Approvers can restore a previously active version (as a NEW version). */
export function VersionHistory({ activeVersion }: { activeVersion: number }) {
  const be = useBackend();
  const toast = useToast();
  const [plans, setPlans] = useState<PlanSummary[] | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const canRestore = be.can('scheduler:approve');

  useEffect(() => {
    let alive = true;
    api
      .plans(20)
      .then((p) => alive && (setPlans(p.items), setLoadErr(null)))
      .catch((e: unknown) => alive && setLoadErr(errText(e)));
    return () => {
      alive = false;
    };
  }, [activeVersion, reloadKey]);

  if (loadErr) return <p className="rounded-xl bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">Version history unavailable: {loadErr}</p>;
  if (!plans) return <p className="px-1 py-2 text-[12px] text-muted">Loading version history…</p>;

  return (
    <ul className="space-y-1.5" aria-label="Schedule version history">
      {plans.map((p) => (
        <VersionRow
          key={p.id}
          p={p}
          activeVersion={activeVersion}
          canRestore={canRestore}
          onRestored={async (restored) => {
            toast.push({ tone: 'success', title: `v${p.version} restored as v${restored.version}`, message: `Committed by ${be.user?.full_name ?? 'you'} · the previous active version stays in history.` });
            await be.refresh();
            setReloadKey((k) => k + 1);
          }}
        />
      ))}
    </ul>
  );
}

function VersionRow({ p, activeVersion, canRestore, onRestored }: { p: PlanSummary; activeVersion: number; canRestore: boolean; onRestored: (restored: PlanSummary) => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const reasonId = useId();
  const restorable = canRestore && p.status === 'superseded';

  const restore = async () => {
    setBusy(true);
    setErr(null);
    try {
      const restored = await api.rollbackPlan(p.id, activeVersion, reason.trim(), newIdempotencyKey());
      setOpen(false);
      setReason('');
      await onRestored(restored);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className={cn('rounded-xl border px-3 py-2', p.status === 'active' ? 'border-success/30 bg-emerald-50/40' : 'border-black/[0.06] bg-white')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="num text-[13px] font-semibold text-ink">v{p.version}</span>
            <Badge tone={STATUS_TONE[p.status]}>{p.status}</Badge>
            <Badge tone="neutral">{p.kind}</Badge>
            <span className="num text-[11.5px] text-muted">{hhmm(p.decided_at ?? p.sim_at)}</span>
          </div>
          <div className="mt-0.5 truncate text-[12px] text-muted" title={p.reason}>
            {p.reason}
          </div>
        </div>
        {restorable && !open && (
          <Button size="sm" variant="secondary" icon={RotateCcw} onClick={() => setOpen(true)} ariaLabel={`Restore v${p.version}`}>
            Restore
          </Button>
        )}
      </div>
      {open && (
        <form
          className="mt-2 rounded-lg bg-canvas px-2.5 py-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim().length >= 3) void restore();
          }}
        >
          <p className="text-[11.5px] text-ink-2">
            <History className="mr-1 inline h-3.5 w-3.5 align-[-2px]" aria-hidden />
            Restores the v{p.version} sequence for patients who have not started, as a new version replacing active v{activeVersion}. Scans in progress are never touched; waiting emergencies block the restore.
          </p>
          <label htmlFor={reasonId} className="mt-2 block text-[11.5px] font-medium text-ink">
            Reason (recorded in the audit trail)
          </label>
          <input
            id={reasonId}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={300}
            className="mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
            placeholder="e.g. emergency re-route caused excessive OPD delays"
          />
          <div className="mt-2 flex justify-end gap-1.5">
            <Button size="sm" variant="ghost" type="button" onClick={() => (setOpen(false), setErr(null))} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" type="submit" disabled={busy || reason.trim().length < 3}>
              Confirm restore
            </Button>
          </div>
        </form>
      )}
      {err && <p className="mt-1.5 text-[12px] font-medium text-red-700">{err}</p>}
    </li>
  );
}
