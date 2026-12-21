import { Bell, CheckCheck, LogOut, PlugZap, RefreshCw, Server, WifiOff } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useBackend } from '../../hooks/useBackend';
import { useT } from '../../i18n';
import { PATIENT_AUDIENCES } from '../../lib/backendView';
import { CLINICAL } from '../../lib/build';
import { cn } from '../../lib/format';
import { StatusDot } from '../layout/primitives';

const SEV_DOT = { info: 'bg-primary', warning: 'bg-warning', critical: 'bg-danger' } as const;
const AUDIENCE_LABEL: Record<string, string> = { staff: 'CT team', transfer: 'Transfers', er: 'Emergency', opd: 'OPD patient', ipd: 'IPD patient' };

export function ConnectionStatus() {
  const be = useBackend();
  const { t: T } = useT();
  if (be.mode === 'probing')
    return (
      <span className="hidden items-center gap-1.5 rounded-full bg-black/[0.04] px-2.5 py-1 text-[11.5px] font-medium text-muted md:inline-flex">
        <RefreshCw className="h-3 w-3 animate-spin" aria-hidden /> {T('conn.connecting')}
      </span>
    );
  if (be.mode === 'demo')
    return (
      <button
        type="button"
        onClick={be.connect}
        title={be.reachable ? T('conn.reachableTitle') : CLINICAL ? T('conn.unreachableClinical') : T('conn.unreachableTitle')}
        className={cn(
          'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11.5px] font-semibold ring-1 ring-inset transition-colors',
          be.reachable ? 'bg-primary/10 text-primary-strong ring-primary/20 hover:bg-primary/15' : 'bg-amber-50 text-amber-800 ring-amber-600/20 hover:bg-amber-100',
        )}
      >
        {be.reachable ? <PlugZap className="h-3.5 w-3.5" aria-hidden /> : <WifiOff className="h-3.5 w-3.5" aria-hidden />}
        {be.reachable ? T('conn.connect') : CLINICAL ? T('conn.retry') : T('conn.offline')}
      </button>
    );
  if (be.mode === 'login')
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-black/[0.04] px-2.5 py-1 text-[11.5px] font-medium text-muted">
        <Server className="h-3.5 w-3.5" aria-hidden /> {T('conn.signIn')}
      </span>
    );
  const live = be.socket === 'open';
  const label = live ? 'Live' : be.socket === 'reconnecting' || be.socket === 'connecting' ? 'Reconnecting' : 'Polling';
  return (
    <div className="flex items-center gap-1.5 sm:gap-2">
      <span
        className={cn('inline-flex items-center gap-1.5 rounded-full px-2 py-1 text-[11.5px] font-semibold ring-1 ring-inset sm:px-2.5', live ? 'bg-success/10 text-success ring-success/20' : 'bg-amber-50 text-amber-800 ring-amber-600/20')}
        title={live ? 'Real-time updates over WebSocket' : `Live channel ${be.socket}; refreshing over REST every 5 s${be.error ? ` — ${be.error}` : ''}`}
      >
        <StatusDot tone={live ? 'success' : 'warning'} pulse={live} />
        <span className="sr-only sm:not-sr-only">{label}</span>
      </span>
      <NotificationBell />
      <span className="hidden text-right leading-tight xl:block">
        <span className="block max-w-[140px] truncate text-[12px] font-semibold text-ink">{be.user?.full_name}</span>
        <span className="block text-[10.5px] capitalize text-muted">{be.user?.role.replace(/_/g, ' ')}</span>
      </span>
      <button type="button" onClick={be.logout} className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-muted transition-colors hover:bg-black/[0.05] hover:text-ink" aria-label="Sign out" title="Sign out">
        <LogOut className="h-4 w-4" aria-hidden />
      </button>
    </div>
  );
}

function NotificationBell() {
  const be = useBackend();
  const [open, setOpen] = useState(false);
  const [showPatient, setShowPatient] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    void be.loadNotifications();
    const onDoc = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const unreadShown = be.unread > 99 ? '99+' : String(be.unread); // name and badge say the same (WCAG 2.5.3)
  const staffItems = be.notifications.filter((n) => !PATIENT_AUDIENCES.has(n.audience));
  const patientCount = be.notifications.length - staffItems.length;
  const visible = showPatient || staffItems.length === 0 ? be.notifications : staffItems;
  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`Notifications, ${unreadShown} unread`}
        className="relative grid h-8 w-8 shrink-0 place-items-center rounded-full text-ink-2 transition-colors hover:bg-black/[0.05]"
      >
        <Bell className="h-4 w-4" aria-hidden />
        {be.unread > 0 && <span className="num absolute -right-0.5 -top-0.5 grid h-4 min-w-4 place-items-center rounded-full bg-danger px-1 text-[9.5px] font-bold text-white">{unreadShown}</span>}
      </button>
      {open && (
        <div role="dialog" aria-label="Notifications" className="fixed left-3 right-3 top-[66px] z-50 overflow-hidden rounded-2xl border border-black/[0.06] bg-white shadow-(--shadow-float) animate-fade-up sm:absolute sm:left-auto sm:right-0 sm:top-10 sm:w-[380px] sm:max-w-[calc(100vw-2rem)]">
          <div className="flex items-center justify-between border-b border-black/[0.06] px-4 py-3">
            <div>
              <div className="text-[14px] font-semibold text-ink">Notifications</div>
              <div className="text-[11px] text-muted">
                {patientCount > 0 ? (
                  <button type="button" onClick={() => setShowPatient((v) => !v)} className="font-medium text-primary hover:underline">
                    {showPatient ? 'Hide patient appointment notices' : `Show ${patientCount} patient appointment notice${patientCount === 1 ? '' : 's'}`}
                  </button>
                ) : (
                  'Operational alerts for your role'
                )}
              </div>
            </div>
            <button type="button" onClick={() => void be.markRead('all')} disabled={be.unread === 0} className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-semibold text-primary hover:bg-primary/10 disabled:opacity-40">
              <CheckCheck className="h-3.5 w-3.5" aria-hidden /> Mark all read
            </button>
          </div>
          <ul className="scroll-thin max-h-[420px] overflow-y-auto">
            {visible.length === 0 && <li className="px-4 py-8 text-center text-[12.5px] text-muted">No notifications for your role yet.</li>}
            {visible.map((n) => (
              <li key={n.id}>
                <button
                  type="button"
                  onClick={() => !n.read_at && void be.markRead(n.id)}
                  className={cn('flex w-full items-start gap-3 border-b border-black/[0.04] px-4 py-2.5 text-left transition-colors hover:bg-canvas', !n.read_at && 'bg-primary/[0.03]')}
                >
                  <span className={cn('mt-1.5 h-2 w-2 shrink-0 rounded-full', n.read_at ? 'bg-black/10' : SEV_DOT[n.severity])} aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-baseline justify-between gap-2">
                      <span className={cn('truncate text-[12.5px]', n.read_at ? 'font-medium text-ink-2' : 'font-semibold text-ink')}>{n.title}</span>
                      <span className="num shrink-0 text-[10.5px] text-subtle">{n.sim_at ? n.sim_at.slice(11, 16) : ''}</span>
                    </span>
                    <span className="mt-0.5 line-clamp-2 block text-[11.5px] leading-snug text-muted">{n.body}</span>
                    <span className="mt-1 flex gap-2 text-[10px] text-subtle">
                      <span className="rounded bg-black/[0.04] px-1 py-px">{AUDIENCE_LABEL[n.audience] ?? n.audience}</span>
                      {n.occurrences > 1 && <span>×{n.occurrences} updates merged</span>}
                      {!n.read_at && <span className="text-primary">unread</span>}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
