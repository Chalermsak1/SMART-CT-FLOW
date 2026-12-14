import { render } from '@testing-library/react';
import type { ReactElement } from 'react';
import { vi } from 'vitest';
import type { AuthUser } from '../api/types';
import { BackendContext, type BackendState } from '../hooks/useBackend';
import { ToastContext, type ToastItem } from '../hooks/useToast';

export interface RenderOptions {
  perms?: string[];
  user?: Partial<AuthUser>;
  backend?: Partial<BackendState>;
}

/** Render a component inside the Backend + Toast contexts with the given permissions. */
export function renderWithBackend(ui: ReactElement, opts: RenderOptions = {}) {
  const toasts: Omit<ToastItem, 'id'>[] = [];
  const refresh = vi.fn(async () => undefined);
  const perms = new Set(opts.perms ?? []);
  const state = {
    mode: 'backend',
    reachable: true,
    user: { id: 1, username: 'radtech', full_name: 'Chief Radiographer (synthetic)', role: 'radiologic_technologist', hospital: null, is_active: true, permissions: [...perms], audiences: ['staff'], ...opts.user } as AuthUser,
    snapshot: null,
    receivedAt: 0,
    socket: 'open',
    error: null,
    notifications: [],
    unread: 0,
    login: vi.fn(),
    logout: vi.fn(),
    useDemo: vi.fn(),
    connect: vi.fn(),
    refresh,
    loadNotifications: vi.fn(),
    markRead: vi.fn(),
    can: (p: string) => perms.has(p),
    ...opts.backend,
  } as BackendState;
  const utils = render(
    <BackendContext.Provider value={state}>
      <ToastContext.Provider value={{ push: (t) => toasts.push(t) }}>{ui}</ToastContext.Provider>
    </BackendContext.Provider>,
  );
  return { ...utils, toasts, refresh, state };
}
