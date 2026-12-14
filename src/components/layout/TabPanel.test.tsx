import { act, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { TabPanel } from './TabPanel';

function Counter() {
  const [n, setN] = useState(0);
  return <button onClick={() => setN(n + 1)}>clicked {n}</button>;
}

describe('TabPanel', () => {
  it('does not mount a tab before it is first opened', () => {
    render(<TabPanel id="twin" active={false}><Counter /></TabPanel>);
    expect(screen.queryByRole('button')).toBeNull();
    expect(document.getElementById('panel-twin')?.hidden).toBe(true);
  });

  it('keeps a visited tab mounted (state preserved) while another tab is shown', () => {
    const { rerender } = render(<TabPanel id="twin" active><Counter /></TabPanel>);
    act(() => screen.getByRole('button').click());
    rerender(<TabPanel id="twin" active={false}><Counter /></TabPanel>);
    expect(document.getElementById('panel-twin')?.hidden).toBe(true);
    rerender(<TabPanel id="twin" active><Counter /></TabPanel>);
    expect(screen.getByRole('button').textContent).toBe('clicked 1');
  });

  it('labels the panel by its tab', () => {
    render(<TabPanel id="predictor" active><p>x</p></TabPanel>);
    const panel = screen.getByRole('tabpanel');
    expect(panel.id).toBe('panel-predictor');
    expect(panel.getAttribute('aria-labelledby')).toBe('tab-predictor');
  });

  it('shows a loading state while a lazily loaded view is fetched', async () => {
    let resolve!: (m: { default: () => React.ReactElement }) => void;
    const { lazy } = await import('react');
    const Slow = lazy(() => new Promise<{ default: () => React.ReactElement }>((r) => (resolve = r)));
    render(<TabPanel id="twin" active><Slow /></TabPanel>);
    expect(screen.getByRole('status').textContent).toMatch(/Loading/);
    await act(async () => resolve({ default: () => <p>loaded view</p> }));
    expect(screen.getByText('loaded view')).toBeTruthy();
  });
});
