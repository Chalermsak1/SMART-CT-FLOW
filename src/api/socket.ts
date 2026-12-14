// Reconnecting WebSocket for /ws/operations with exponential backoff + jitter and keep-alive pings.
import { API_BASE } from './client';
import type { WsMessage } from './types';

export type SocketStatus = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed' | 'unauthorized';

export interface OperationsSocket {
  close: () => void;
  send: (msg: unknown) => void;
}

export function wsUrl(token: string): string {
  const base = API_BASE || window.location.origin;
  const u = new URL('/ws/operations', base);
  u.protocol = u.protocol === 'https:' ? 'wss:' : 'ws:';
  u.searchParams.set('token', token);
  return u.toString();
}

export function connectOperations(
  getToken: () => string | null,
  onMessage: (m: WsMessage) => void,
  onStatus: (s: SocketStatus, attempt: number) => void,
): OperationsSocket {
  let ws: WebSocket | null = null;
  let attempt = 0;
  let closed = false;
  let retryTimer: number | undefined;
  let pingTimer: number | undefined;

  const schedule = () => {
    if (closed) return;
    attempt += 1;
    const delay = Math.min(15_000, 500 * 2 ** Math.min(attempt, 5)) * (0.7 + Math.random() * 0.6);
    onStatus('reconnecting', attempt);
    retryTimer = window.setTimeout(open, delay);
  };

  function open() {
    const token = getToken();
    if (!token || closed) {
      onStatus('closed', attempt);
      return;
    }
    onStatus(attempt === 0 ? 'connecting' : 'reconnecting', attempt);
    try {
      ws = new WebSocket(wsUrl(token));
    } catch {
      schedule();
      return;
    }
    ws.onopen = () => {
      attempt = 0;
      onStatus('open', 0);
      window.clearInterval(pingTimer);
      pingTimer = window.setInterval(() => ws?.readyState === WebSocket.OPEN && ws.send(JSON.stringify({ type: 'ping' })), 25_000);
    };
    ws.onmessage = (ev) => {
      try {
        onMessage(JSON.parse(ev.data as string) as WsMessage);
      } catch {
        /* ignore malformed frames */
      }
    };
    ws.onclose = (ev) => {
      window.clearInterval(pingTimer);
      ws = null;
      if (closed) return;
      if (ev.code === 4401) {
        onStatus('unauthorized', attempt);
        return;
      }
      schedule();
    };
    ws.onerror = () => ws?.close();
  }

  open();
  return {
    close() {
      closed = true;
      window.clearTimeout(retryTimer);
      window.clearInterval(pingTimer);
      ws?.close();
      onStatus('closed', attempt);
    },
    send(msg: unknown) {
      if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
    },
  };
}
