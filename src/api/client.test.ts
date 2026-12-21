import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, auth } from './client';

type Call = { url: string; init: RequestInit };

describe('request: browser session', () => {
  let calls: Call[];
  const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

  beforeEach(() => {
    calls = [];
    auth.setCsrf(null);
  });
  afterEach(() => vi.unstubAllGlobals());

  const stub = (...responses: Response[]) =>
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: RequestInit) => {
        calls.push({ url, init });
        return responses.shift() ?? reply(200, {});
      }),
    );
  const header = (c: Call, name: string) => new Headers(c.init.headers).get(name);

  it('signs in for a cookie session, keeps only the CSRF token and never a bearer token', async () => {
    stub(reply(200, { token_type: 'cookie', csrf_token: 'csrf-1', expires_in: 60, user: { username: 'radtech' } }));
    const res = await api.login('radtech', 'pw-123456');
    expect(JSON.parse(calls[0].init.body as string)).toEqual({ username: 'radtech', password: 'pw-123456', session: 'cookie' });
    expect(res.user.username).toBe('radtech');
    expect(auth.csrf).toBe('csrf-1');
    expect(header(calls[0], 'Authorization')).toBeNull();
    expect(sessionStorage.getItem('smartct.token')).toBeNull();
  });

  it('sends the cookie with every request and the CSRF token only with changes', async () => {
    auth.setCsrf('csrf-2');
    stub(reply(200, { ok: true }), reply(200, { ok: true }));
    await api.me();
    await api.readAllNotifications();
    expect(calls.every((c) => c.init.credentials === 'include')).toBe(true);
    expect(header(calls[0], 'X-CSRF-Token')).toBeNull();
    expect(header(calls[1], 'X-CSRF-Token')).toBe('csrf-2');
  });

  it('restores the CSRF token of a reloaded page from /auth/me', async () => {
    stub(reply(200, { username: 'analyst', csrf_token: 'csrf-3' }));
    await api.me();
    expect(auth.csrf).toBe('csrf-3');
  });

  it('a missing session on first load is not reported as an expired one', async () => {
    const expired = vi.fn();
    auth.onUnauthorized(expired);
    stub(reply(401, { error: { code: 'unauthorized', message: 'Not authenticated' } }), reply(401, { error: { code: 'unauthorized', message: 'Invalid or expired token' } }));
    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(expired).not.toHaveBeenCalled();
    await expect(api.snapshot()).rejects.toMatchObject({ status: 401 });
    expect(expired).toHaveBeenCalledTimes(1);
    auth.onUnauthorized(null);
  });

  it('signing out clears the CSRF token and asks the server to drop the cookie', async () => {
    auth.setCsrf('csrf-4');
    stub(new Response(null, { status: 204 }));
    await api.logout();
    expect(calls[0].url).toMatch(/\/api\/v1\/auth\/logout$/);
    expect(calls[0].init.method).toBe('POST');
    expect(auth.csrf).toBeNull();
  });

  it('signing in waits for a sign-out still on its way, so the sign-out cannot revoke the new session', async () => {
    let finishLogout: (r: Response) => void = () => {};
    const order: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        order.push(String(url).replace(/.*\/auth\//, ''));
        if (String(url).endsWith('/auth/logout')) return new Promise<Response>((res) => (finishLogout = res));
        return Promise.resolve(reply(200, { token_type: 'cookie', csrf_token: 'csrf-5', expires_in: 60, user: { username: 'nurse' } }));
      }),
    );
    void api.logout();
    const signingIn = api.login('nurse', 'pw-123456');
    await new Promise((r) => setTimeout(r, 20));
    expect(order).toEqual(['logout']);
    finishLogout(new Response(null, { status: 204 }));
    await signingIn;
    expect(order).toEqual(['logout', 'login']);
    expect(auth.csrf).toBe('csrf-5');
  });

  it('a failed sign-out does not block the next sign-in', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) =>
        String(url).endsWith('/auth/logout')
          ? Promise.reject(new TypeError('network down'))
          : Promise.resolve(reply(200, { token_type: 'cookie', csrf_token: 'csrf-6', expires_in: 60, user: { username: 'nurse' } })),
      ),
    );
    await expect(api.logout()).rejects.toThrow();
    await expect(api.login('nurse', 'pw-123456')).resolves.toMatchObject({ csrf_token: 'csrf-6' });
  });
});
