import { screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { api } from '../api/client';
import { BackendLive } from '../components/backend/BackendLive';
import { LoginDialog } from '../components/backend/LoginDialog';
import App from '../App';
import { Header } from '../components/layout/Header';
import { makeSnapshot } from '../test/fixtures';
import { renderWithBackend } from '../test/render';

vi.mock('./build', () => ({ CLINICAL: true }));

describe('clinical build', () => {
  it('has no simulation controls and no offline demo, and says Register emergency', () => {
    vi.spyOn(api, 'scenarios').mockResolvedValue({});
    renderWithBackend(<BackendLive />, {
      perms: ['simulation:control', 'emergency:create', 'scheduler:approve'],
      backend: { snapshot: makeSnapshot(), error: 'Server unreachable', socket: 'closed' },
    });
    expect(screen.queryByRole('button', { name: /Resume|Pause/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /\+5 min/ })).toBeNull();
    expect(screen.queryByRole('combobox', { name: 'Scenario' })).toBeNull();
    expect(screen.queryByText(/offline demo/i)).toBeNull();
    expect(screen.getByRole('button', { name: 'Register emergency' })).toBeTruthy();
    expect(screen.queryByText(/Inject/i)).toBeNull();
  });

  it('lists no demo accounts at sign-in and offers no offline demo', () => {
    renderWithBackend(<LoginDialog />, { backend: { mode: 'login', user: null } });
    expect(screen.getByText('Sign in to Smart CT Flow')).toBeTruthy();
    expect(screen.queryByText(/demo accounts/i)).toBeNull();
    expect(screen.queryByText(/offline demo/i)).toBeNull();
  });

  it('shows only the live view: no Digital Twin or AI Predictor tabs', () => {
    renderWithBackend(<Header tab="live" onTab={() => undefined} liveTime={600} liveRunning={false} speedLabel="1×" />);
    expect(screen.queryByRole('tab', { name: /Digital Twin/ })).toBeNull();
    expect(screen.queryByRole('tab', { name: /AI Predictor/ })).toBeNull();
  });

  it('shows a server-unavailable notice instead of the synthetic demo when the server cannot be reached', async () => {
    vi.spyOn(api, 'health').mockRejectedValue(new Error('offline'));
    renderWithBackend(<App />);
    expect(await screen.findByText(/Cannot reach the Smart CT Flow server/)).toBeTruthy();
    expect(screen.queryByText(/offline demo/i)).toBeNull();
  });
});
