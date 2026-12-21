import { CircleAlert, CircleCheck, Info, Siren, X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ToastContext } from '../../hooks/useToast';
import type { ToastItem } from '../../hooks/useToast';
import { cn } from '../../lib/format';

const ICON = { info: Info, success: CircleCheck, warning: CircleAlert, critical: Siren };
const TONE = {
  info: 'text-primary bg-primary/10',
  success: 'text-success bg-success/10',
  warning: 'text-warning bg-warning/10',
  critical: 'text-danger bg-danger/10',
};
const MAX_VISIBLE = 2;
const DISMISS_MS = 6000;

const toastKey = (t: Pick<ToastItem, 'dedupKey' | 'tone' | 'title' | 'message'>) => t.dedupKey ?? `${t.tone}|${t.title}|${t.message ?? ''}`;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const idRef = useRef(0);
  const timers = useRef(new Map<number, number>());

  const clearTimer = useCallback((id: number) => {
    const h = timers.current.get(id);
    if (h !== undefined) {
      window.clearTimeout(h);
      timers.current.delete(id);
    }
  }, []);

  const dismiss = useCallback(
    (id: number) => {
      clearTimer(id);
      setItems((xs) => xs.filter((x) => x.id !== id));
    },
    [clearTimer],
  );

  const schedule = useCallback(
    (id: number) => {
      clearTimer(id);
      timers.current.set(
        id,
        window.setTimeout(() => dismiss(id), DISMISS_MS),
      );
    },
    [clearTimer, dismiss],
  );

  useEffect(
    () => () => {
      timers.current.forEach((h) => window.clearTimeout(h));
      timers.current.clear();
    },
    [],
  );

  const push = useCallback(
    (t: Omit<ToastItem, 'id'>) => {
      const k = toastKey(t);
      setItems((xs) => {
        const idx = xs.findIndex((x) => toastKey(x) === k);
        if (idx >= 0) {
          const existing = xs[idx];
          const updated: ToastItem = { ...existing, ...t, id: existing.id, count: (existing.count ?? 1) + 1 };
          schedule(existing.id);
          return [...xs.slice(0, idx), ...xs.slice(idx + 1), updated];
        }
        if (xs.length >= MAX_VISIBLE) {
          const bgIdx = xs.findIndex((x) => x.background);
          if (t.background) {
            // Background alerts never evict user-action confirmations (they stay in the notification bell).
            if (bgIdx === -1) return xs;
            clearTimer(xs[bgIdx].id);
            const id = ++idRef.current;
            schedule(id);
            return [...xs.slice(0, bgIdx), ...xs.slice(bgIdx + 1), { ...t, id, count: 1 }];
          }
          // User-action toast: evict the oldest background toast first, otherwise the oldest toast.
          const dropIdx = bgIdx >= 0 ? bgIdx : 0;
          clearTimer(xs[dropIdx].id);
          const id = ++idRef.current;
          schedule(id);
          return [...xs.slice(0, dropIdx), ...xs.slice(dropIdx + 1), { ...t, id, count: 1 }];
        }
        const id = ++idRef.current;
        schedule(id);
        return [...xs, { ...t, id, count: 1 }];
      });
    },
    [clearTimer, schedule],
  );

  const api = useMemo(() => ({ push }), [push]);
  return (
    <ToastContext.Provider value={api}>
      {children}
      {/* Below dialogs (z-50): a dialog is the task in hand, and its footer actions sit where toasts stack. Toasts
          raised while one is open stay visible behind it, and live notifications stay in the bell. */}
      <div className="pointer-events-none fixed bottom-5 right-5 z-[45] flex w-[380px] max-w-[calc(100vw-2rem)] flex-col gap-2" role="region" aria-live="polite" aria-label="Notifications">
        {items.map((t) => {
          const Icon = ICON[t.tone];
          return (
            <div key={t.id} className="pointer-events-auto flex items-start gap-3 rounded-2xl border border-black/[0.06] bg-white/95 p-3.5 shadow-(--shadow-float) backdrop-blur-xl animate-fade-up" role="status">
              <span className={cn('grid h-8 w-8 shrink-0 place-items-center rounded-full', TONE[t.tone])}>
                <Icon className="h-4 w-4" aria-hidden />
              </span>
              <div className="min-w-0 flex-1">
                <p className="flex items-baseline gap-1.5 text-[13.5px] font-semibold text-ink">
                  <span className="min-w-0 flex-1">{t.title}</span>
                  {(t.count ?? 1) > 1 && <span className="num shrink-0 rounded-full bg-black/[0.06] px-1.5 py-px text-[10.5px] font-semibold text-ink-2">×{t.count}</span>}
                </p>
                {t.message && <p className="mt-0.5 text-[12.5px] leading-snug text-muted">{t.message}</p>}
              </div>
              <button type="button" onClick={() => dismiss(t.id)} className="grid h-6 w-6 shrink-0 place-items-center rounded-full text-subtle hover:bg-black/[0.05] hover:text-ink" aria-label="Dismiss notification">
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}
