import { useId, useState } from 'react';
import { ApiError, api } from '../../api/client';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { cn } from '../../lib/format';
import { Badge, Button } from '../layout/primitives';

const LABEL: Record<1 | 2 | 3, string> = { 1: 'critical', 2: 'urgent', 3: 'routine' };
const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');
const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2 py-1 text-[12px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40';

/**
 * Clinical priority is set by authorised staff (radiologist / admin), with a reason that is audited.
 * The change is used by the next optimization; it does not move anyone by itself.
 */
export function PriorityControl({ examId, pseudoId, priority }: { examId: number; pseudoId: string; priority: 1 | 2 | 3 }) {
  const be = useBackend();
  const toast = useToast();
  const ids = { p: useId(), r: useId() };
  const [open, setOpen] = useState(false);
  const [next, setNext] = useState<1 | 2 | 3>(priority);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (!be.can('exams:priority'))
    return priority < 3 ? (
      <Badge tone={priority === 1 ? 'warning' : 'neutral'} title={`Clinical priority ${priority} (${LABEL[priority]})`}>
        P{priority}
      </Badge>
    ) : null;

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.setExamPriority(examId, next, reason.trim());
      toast.push({ tone: 'info', title: `${pseudoId} priority P${priority} → P${next}`, message: 'Recorded in the audit trail. It takes effect at the next approved re-plan — use Re-optimize to propose one.' });
      setOpen(false);
      setReason('');
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button
        type="button"
        onClick={() => (setOpen((v) => !v), setNext(priority))}
        aria-expanded={open}
        aria-label={`Set priority for ${pseudoId} (now P${priority} ${LABEL[priority]})`}
        className={cn('shrink-0 rounded-md px-1.5 py-px text-[10.5px] font-semibold ring-1 ring-inset transition-colors hover:bg-black/[0.04]', priority === 1 ? 'text-amber-800 ring-amber-300' : 'text-ink-2 ring-black/[0.12]')}
      >
        P{priority}
      </button>
      {open && (
        <form
          className="basis-full rounded-lg bg-white p-2 ring-1 ring-inset ring-black/[0.08]"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <div className="grid gap-2 sm:grid-cols-[120px_1fr]">
            <div>
              <label htmlFor={ids.p} className="text-[11px] font-medium text-ink">
                Priority
              </label>
              <select id={ids.p} className={field} value={next} onChange={(e) => setNext(Number(e.target.value) as 1 | 2 | 3)}>
                {([1, 2, 3] as const).map((v) => (
                  <option key={v} value={v}>
                    P{v} · {LABEL[v]}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor={ids.r} className="text-[11px] font-medium text-ink">
                Reason (audited)
              </label>
              <input id={ids.r} className={field} value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} placeholder="clinical justification" />
            </div>
          </div>
          <div className="mt-2 flex items-center justify-end gap-1.5">
            {err && <p className="mr-auto text-[11.5px] font-medium text-red-700">{err}</p>}
            <Button size="sm" variant="ghost" onClick={() => setOpen(false)} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" type="submit" disabled={busy || next === priority || reason.trim().length < 3}>
              Save priority
            </Button>
          </div>
        </form>
      )}
    </>
  );
}
