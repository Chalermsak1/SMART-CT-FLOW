import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { connectOperations, type SocketStatus } from './socket';

class FakeWebSocket {
  static OPEN = 1;
  static instances: FakeWebSocket[] = [];
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  url: string;
  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }
  send(data: string) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
  }
  // test helpers
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  receive(msg: unknown) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
  serverClose(code: number) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
}

describe('connectOperations', () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal('WebSocket', FakeWebSocket);
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('authenticates with the session cookie: the first message carries no token, nor does the URL', () => {
    const sock = connectOperations(() => true, () => {}, () => {});
    const ws = FakeWebSocket.instances[0];
    expect(ws.url).toMatch(/\/ws\/operations$/);
    ws.open();
    expect(JSON.parse(ws.sent[0])).toEqual({ type: 'auth' });
    sock.close();
  });

  it('does not connect when signed out', () => {
    const statuses: SocketStatus[] = [];
    connectOperations(() => false, () => {}, (s) => statuses.push(s));
    expect(FakeWebSocket.instances).toHaveLength(0);
    expect(statuses).toEqual(['closed']);
  });

  it('reports open only after the server confirms authentication with hello', () => {
    const statuses: SocketStatus[] = [];
    const sock = connectOperations(() => true, () => {}, (s) => statuses.push(s));
    const ws = FakeWebSocket.instances[0];
    ws.open();
    expect(statuses).not.toContain('open');
    ws.receive({ type: 'hello', data: { user: 'radtech' } });
    expect(statuses.at(-1)).toBe('open');
    sock.close();
  });

  it('stops reconnecting when the server refuses the credentials', () => {
    const statuses: SocketStatus[] = [];
    connectOperations(() => true, () => {}, (s) => statuses.push(s));
    FakeWebSocket.instances[0].open();
    FakeWebSocket.instances[0].serverClose(4401);
    vi.advanceTimersByTime(60_000);
    expect(statuses.at(-1)).toBe('unauthorized');
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it('reconnects with back-off after an unexpected close', () => {
    connectOperations(() => true, () => {}, () => {});
    FakeWebSocket.instances[0].open();
    FakeWebSocket.instances[0].receive({ type: 'hello', data: {} });
    FakeWebSocket.instances[0].serverClose(1006);
    vi.advanceTimersByTime(20_000);
    expect(FakeWebSocket.instances.length).toBeGreaterThanOrEqual(2);
  });
});
