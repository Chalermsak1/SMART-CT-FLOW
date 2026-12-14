import { createContext, useContext } from 'react';
import type { SocketStatus } from '../api/socket';
import type { AuthUser, NotificationItem, Snapshot } from '../api/types';

/**
 * probing — checking whether the Smart CT Flow API is reachable
 * login   — API reachable, waiting for a staff sign-in
 * backend — signed in; Live view is driven by the server (REST + WebSocket)
 * demo    — offline synthetic demo: the in-browser discrete-event simulation
 */
export type BackendMode = 'probing' | 'login' | 'backend' | 'demo';

export interface BackendState {
  mode: BackendMode;
  reachable: boolean;
  user: AuthUser | null;
  snapshot: Snapshot | null;
  /** performance.now() when the snapshot was received (for clock interpolation). */
  receivedAt: number;
  socket: SocketStatus;
  error: string | null;
  notifications: NotificationItem[];
  unread: number;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  useDemo: () => void;
  connect: () => void;
  refresh: () => Promise<void>;
  loadNotifications: () => Promise<void>;
  markRead: (id: number | 'all') => Promise<void>;
  can: (perm: string) => boolean;
}

const noop = () => undefined;
const noopAsync = async () => undefined;

export const BackendContext = createContext<BackendState>({
  mode: 'demo',
  reachable: false,
  user: null,
  snapshot: null,
  receivedAt: 0,
  socket: 'idle',
  error: null,
  notifications: [],
  unread: 0,
  login: noopAsync,
  logout: noop,
  useDemo: noop,
  connect: noop,
  refresh: noopAsync,
  loadNotifications: noopAsync,
  markRead: noopAsync,
  can: () => false,
});

export const useBackend = () => useContext(BackendContext);
