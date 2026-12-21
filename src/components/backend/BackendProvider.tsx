import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { ApiError, api, auth } from '../../api/client';
import { connectOperations } from '../../api/socket';
import type { OperationsSocket, SocketStatus } from '../../api/socket';
import type { AuthUser, NotificationItem, OpEvent, Snapshot, WsMessage } from '../../api/types';
import { BackendContext } from '../../hooks/useBackend';
import type { BackendMode, BackendState } from '../../hooks/useBackend';
import { useIdleSignOut } from '../../hooks/useIdleSignOut';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import { PATIENT_AUDIENCES, notificationSubjectKey, shouldToast } from '../../lib/backendView';

const POLL_MS = 5000;
const PROBE_MS = 20000;

const message = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : 'Unexpected error');

export function BackendProvider({ children }: { children: ReactNode }) {
  const toast = useToast();
  const [mode, setMode] = useState<BackendMode>('probing');
  const [reachable, setReachable] = useState(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [receivedAt, setReceivedAt] = useState(0);
  const [socket, setSocket] = useState<SocketStatus>('idle');
  const [error, setError] = useState<string | null>(null);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [unread, setUnread] = useState(0);
  const sockRef = useRef<OperationsSocket | null>(null);
  const signedIn = useRef(false); // the socket reconnects only while a session is open
  const toastRef = useRef(toast);
  const notifsRef = useRef<NotificationItem[]>([]);
  useEffect(() => {
    toastRef.current = toast;
  }, [toast]);
  useEffect(() => {
    notifsRef.current = notifications;
  }, [notifications]);

  const acceptSnapshot = useCallback((s: Snapshot) => {
    setSnapshot((prev) => {
      // WebSocket snapshots carry no clinical fields and no fresh projection; keep the richer
      // REST copy's events if the push is older than what we already have.
      if (prev && prev.clock.minute > s.clock.minute + 1e-6 && prev.clock.service_day === s.clock.service_day) return prev;
      return s;
    });
    setReceivedAt(performance.now());
    setError(null);
  }, []);

  const refresh = useCallback(async () => {
    try {
      acceptSnapshot(await api.snapshot());
    } catch (e) {
      setError(message(e));
      if (e instanceof ApiError && e.status === 0) setReachable(false);
    }
  }, [acceptSnapshot]);

  const loadNotifications = useCallback(async () => {
    try {
      const page = await api.notifications(40);
      setNotifications(page.items);
      setUnread(page.staff_unread ?? page.unread);
    } catch {
      /* the bell keeps its last state */
    }
  }, []);

  const onWs = useCallback(
    (m: WsMessage) => {
      if (m.type === 'snapshot') acceptSnapshot((m as { data: Snapshot }).data);
      else if (m.type === 'event') {
        const ev = (m as { data: OpEvent }).data;
        setSnapshot((prev) => (prev && !prev.events.some((x) => x.id === ev.id) ? { ...prev, events: [ev, ...prev.events].slice(0, 80) } : prev));
      } else if (m.type === 'notification') {
        const n = (m as { data: NotificationItem }).data;
        const key = notificationSubjectKey(n);
        const dup = notifsRef.current.find((x) => x.id === n.id || notificationSubjectKey(x) === key);
        const isNewUnread = (!dup || dup.read_at !== null) && !PATIENT_AUDIENCES.has(n.audience);
        setNotifications((xs) => {
          const prev = xs.find((x) => x.id === n.id || notificationSubjectKey(x) === key);
          const merged = prev ? { ...n, occurrences: Math.max(n.occurrences, prev.occurrences) } : n;
          return [merged, ...xs.filter((x) => x.id !== n.id && notificationSubjectKey(x) !== key)].slice(0, 60);
        });
        if (isNewUnread) setUnread((u) => u + 1);
        if (shouldToast(n)) toastRef.current.push({ tone: n.severity === 'critical' ? 'critical' : 'warning', title: n.title, message: n.body, dedupKey: key, background: true });
      }
    },
    [acceptSnapshot],
  );

  const openSocket = useCallback(() => {
    sockRef.current?.close();
    sockRef.current = connectOperations(() => signedIn.current, onWs, (s) => setSocket(s));
  }, [onWs]);

  const enterBackend = useCallback(
    async (u: AuthUser) => {
      signedIn.current = true;
      setUser(u);
      setMode('backend');
      await refresh();
      void loadNotifications();
      openSocket();
    },
    [refresh, loadNotifications, openSocket],
  );

  const probe = useCallback(async () => {
    try {
      await api.health();
      setReachable(true);
    } catch {
      setReachable(false);
      setMode('demo');
      return;
    }
    try {
      // a session cookie from earlier in this browser session (e.g. a reload) signs straight back in
      await enterBackend(await api.me());
      return;
    } catch {
      auth.setCsrf(null);
    }
    setMode('login');
  }, [enterBackend]);

  // first contact
  useEffect(() => {
    const id = window.setTimeout(() => void probe(), 0);
    return () => {
      window.clearTimeout(id);
      sockRef.current?.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // session expiry → back to sign-in
  useEffect(() => {
    auth.onUnauthorized(() => {
      signedIn.current = false;
      sockRef.current?.close();
      setUser(null);
      setMode('login');
      toastRef.current.push({ tone: 'warning', title: 'Session expired', message: 'Please sign in again.' });
    });
    return () => auth.onUnauthorized(null);
  }, []);

  // REST polling whenever the live channel is not open (reconnecting / proxy without WS)
  useEffect(() => {
    if (mode !== 'backend' || socket === 'open') return;
    const id = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(id);
  }, [mode, socket, refresh]);

  // in demo mode, keep checking whether the server came back (offer to connect, never auto-switch)
  useEffect(() => {
    if (mode !== 'demo') return;
    const probe = () =>
      api.health().then(
        () => setReachable(true),
        () => setReachable(false),
      );
    const id = window.setInterval(probe, PROBE_MS);
    return () => window.clearInterval(id);
  }, [mode]);

  const login = useCallback(
    async (username: string, password: string) => {
      const res = await api.login(username, password);
      try {
        await api.me(); // the browser must have kept the session cookie
      } catch (e) {
        if (e instanceof ApiError && e.status === 401)
          throw new ApiError(401, 'cookie_rejected', 'Signed in, but the browser did not keep the session cookie. Open the app over HTTPS, or for a local http demo set SMARTCT_SESSION_COOKIE_SECURE=false.');
        throw e;
      }
      await enterBackend(res.user);
      toastRef.current.push({ tone: 'success', title: `Signed in as ${res.user.full_name}`, message: `Role: ${res.user.role.replace(/_/g, ' ')} · live data from the Smart CT Flow server` });
    },
    [enterBackend],
  );

  const logout = useCallback(() => {
    signedIn.current = false;
    sockRef.current?.close();
    void api.logout().catch(() => auth.setCsrf(null));
    setUser(null);
    setSnapshot(null);
    setNotifications([]);
    setUnread(0);
    setMode('login');
  }, []);

  const useDemo = useCallback(() => {
    sockRef.current?.close();
    setMode('demo');
  }, []);

  const markRead = useCallback(
    async (id: number | 'all') => {
      try {
        if (id === 'all') await api.readAllNotifications();
        else await api.readNotification(id);
      } catch (e) {
        toastRef.current.push({ tone: 'warning', title: 'Could not update notification', message: message(e) });
      }
      await loadNotifications();
    },
    [loadNotifications],
  );

  const can = useCallback((perm: string) => !!user?.permissions.includes(perm), [user]);

  // Shared computers: sign out after the department's idle time; the server also revokes the token on logout.
  const { t } = useT();
  const idleMin = mode === 'backend' && user ? (user.idle_signout_min ?? 15) : null;
  const idleSignOut = useCallback(() => {
    logout();
    toastRef.current.push({ tone: 'info', title: t('idle.signedOut', { n: idleMin ?? 15 }) });
  }, [logout, t, idleMin]);
  const { secondsLeft } = useIdleSignOut(idleMin, idleSignOut);

  const value = useMemo<BackendState>(
    () => ({
      mode,
      reachable,
      user,
      snapshot,
      receivedAt,
      socket,
      error,
      notifications,
      unread,
      login,
      logout,
      useDemo,
      connect: () => {
        setMode('probing');
        void probe();
      },
      refresh,
      loadNotifications,
      markRead,
      can,
    }),
    [mode, reachable, user, snapshot, receivedAt, socket, error, notifications, unread, login, logout, useDemo, probe, refresh, loadNotifications, markRead, can],
  );

  return (
    <BackendContext.Provider value={value}>
      {children}
      {secondsLeft != null && (
        <div role="alert" className="fixed inset-x-0 bottom-4 z-50 mx-auto w-fit max-w-[92vw] rounded-2xl bg-ink px-4 py-2.5 text-[13.5px] font-medium text-white shadow-lg">
          {t('idle.warning', { s: secondsLeft })}
        </div>
      )}
    </BackendContext.Provider>
  );
}
