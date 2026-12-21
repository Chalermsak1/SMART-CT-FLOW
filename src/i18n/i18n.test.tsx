import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LanguageProvider, LanguageSwitch, initialLang, useT } from './index';
import { messages } from './messages';
import { CardHeader } from '../components/layout/primitives';

function Probe() {
  const { t } = useT();
  return <h2>{t('needs.title')}</h2>;
}

describe('Thai/English', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => {
    vi.restoreAllMocks();
    document.documentElement.lang = '';
  });

  it('has a non-empty Thai and English text for every message', () => {
    for (const [key, m] of Object.entries(messages)) {
      expect(m.th.trim(), `${key} th`).not.toBe('');
      expect(m.en.trim(), `${key} en`).not.toBe('');
    }
  });

  it('switches the Needs-you-now heading to Thai and sets the page language', () => {
    render(
      <LanguageProvider>
        <LanguageSwitch />
        <Probe />
      </LanguageProvider>,
    );
    expect(screen.getByRole('heading', { name: 'Needs you now' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /ภาษาไทย/ }));
    expect(screen.getByRole('heading', { name: 'งานที่รอคุณ' })).toBeTruthy();
    expect(document.documentElement.lang).toBe('th');
  });

  it('keeps the chosen language after a remount', () => {
    const first = render(
      <LanguageProvider>
        <LanguageSwitch />
        <Probe />
      </LanguageProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: /ภาษาไทย/ }));
    first.unmount();
    render(
      <LanguageProvider>
        <Probe />
      </LanguageProvider>,
    );
    expect(screen.getByRole('heading', { name: 'งานที่รอคุณ' })).toBeTruthy();
  });

  it('starts in Thai for a Thai browser and in English otherwise', () => {
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('th-TH');
    expect(initialLang()).toBe('th');
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('en-GB');
    expect(initialLang()).toBe('en');
  });

  it('fills named values into a message', () => {
    function Count() {
      const { t } = useT();
      return <p>{t('needs.decisions', { n: 3 })}</p>;
    }
    render(<Count />);
    expect(screen.getByText('3 decisions waiting')).toBeTruthy();
  });

  it('renders English without a provider, so existing components and tests keep working', () => {
    render(<Probe />);
    expect(screen.getByRole('heading', { name: 'Needs you now' })).toBeTruthy();
    act(() => undefined);
  });

  it('leads panel headings with the Thai title in Thai and keeps the English one beside it', () => {
    localStorage.setItem('smartct.lang', 'th');
    render(
      <LanguageProvider>
        <CardHeader title="Schedule Approvals" thai="อนุมัติการเปลี่ยนตาราง" />
      </LanguageProvider>,
    );
    const h = screen.getByRole('heading');
    expect(h.textContent?.startsWith('อนุมัติการเปลี่ยนตาราง')).toBe(true);
    expect(h.textContent).toContain('Schedule Approvals');
  });
});
