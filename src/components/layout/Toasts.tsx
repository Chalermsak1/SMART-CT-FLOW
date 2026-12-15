import { CircleAlert, CircleCheck, Info, Siren, X } from 'lucide-react';
import { useCallback, useMemo, useRef, useState } from 'react';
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

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const idRef = useRef(0);
  const dismiss = useCallback((id: number) => setItems((xs) => xs.filter((x) => x.id !== id)), []);
  const push = useCallback(
    (t: Omit<ToastItem, 'id'>) => {
      const id = ++idRef.current;
      setItems((xs) => [...xs.slice(-3), { ...t, id }]);
      window.setTimeout(() => dismiss(id), 6000);
    },
    [dismiss],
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
            <div key={t.id} className="pointer-events-auto flex items-start gap-3 rounded-2xl border border-black/[0.06] bg-white/90 p-3.5 shadow-(--shadow-float) backdrop-blur-xl animate-fade-up" role="status">
              <span className={cn('grid h-8 w-8 shrink-0 place-items-center rounded-full', TONE[t.tone])}>
                <Icon className="h-4 w-4" aria-hidden />
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-[13.5px] font-semibold text-ink">{t.title}</p>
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
