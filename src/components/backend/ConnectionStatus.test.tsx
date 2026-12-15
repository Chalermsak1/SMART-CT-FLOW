import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { renderWithBackend } from '../../test/render';
import { ConnectionStatus } from './ConnectionStatus';

describe('notification bell', () => {
  it('names the unread count the way the badge shows it (WCAG 2.5.3 label in name), also past 99', () => {
    renderWithBackend(<ConnectionStatus />, { backend: { unread: 186 } });
    const bell = screen.getByRole('button', { name: 'Notifications, 99+ unread' });
    expect(bell.textContent).toBe('99+');
  });

  it('shows the exact count up to 99', () => {
    renderWithBackend(<ConnectionStatus />, { backend: { unread: 7 } });
    expect(screen.getByRole('button', { name: 'Notifications, 7 unread' }).textContent).toBe('7');
  });
});
