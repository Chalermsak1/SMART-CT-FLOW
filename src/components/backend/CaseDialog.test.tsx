import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../api/client';
import type { CaseFact, CaseView, FactKey } from '../../api/types';
import { axeViolations } from '../../test/axe';
import { renderWithBackend } from '../../test/render';
import { CaseProvider } from './CaseDialog';
import { useCase } from './caseContext';

const empty = (key: FactKey, label: string): CaseFact => ({
  key, label, state: 'not_known', value: null, reported_value: null, channel: null, source_note: null, happened_at: null,
  recorded_at: null, recorded_by: null, checked_by: null, checked_at: null, ack_by: null, ack_at: null, needs_ack: false,
});
const reported = (f: CaseFact, value: CaseFact['value']): CaseFact => ({
  ...f, state: 'reported', value, channel: 'line', happened_at: '2026-12-20T13:55:00+07:00', recorded_at: '2026-12-20T14:02:00+07:00', recorded_by: 'Coordinator B (synthetic)',
});

function view(over: Partial<CaseView> = {}, facts?: CaseFact[]): CaseView {
  return {
    kind: 'transfer', id: 7, code: 'TR-007', status: 'arrived', urgency: 'urgent', pseudo_id: 'SYN-1234', from: 'Hospital A (synthetic)',
    protocol: 'cta', contrast: true, accepting_physician: 'Dr. Test (synthetic)', acceptance_channel: 'phone', eta: 860, eta_source: 'staff', arrived: 865,
    pathway: 'referral_urgent', rule: { await_egfr: true, hold_until: 'reported' },
    facts: facts ?? [
      empty('prev_contrast_reaction', 'previous contrast reaction'),
      reported(empty('kidney_risk', 'kidney disease / dialysis'), 'no'),
      reported(empty('egfr', 'eGFR'), { value: 58, test_date: '15 ธ.ค.' }),
      empty('iv_line', 'IV line'),
      empty('weight', 'weight'),
      empty('outside_imaging', 'imaging done elsewhere'),
    ],
    outside_imaging_decision: null,
    timeline: [{ what: 'readiness.report', happened_at: '2026-12-20T13:55:00+07:00', recorded_at: '2026-12-20T14:02:00+07:00', by: 'Coordinator B (synthetic)', role: 'transfer_coordinator', how: 'line', detail: { key: 'egfr' } }],
    ...over,
  };
}

function Opener() {
  const c = useCase();
  return (
    <button type="button" onClick={() => c?.openCase('transfer', 7)}>
      Open case TR-007
    </button>
  );
}

const open = async (perms: string[], v: CaseView = view()) => {
  vi.spyOn(api, 'caseView').mockResolvedValue(v);
  const utils = renderWithBackend(
    <CaseProvider>
      <Opener />
    </CaseProvider>,
    { perms },
  );
  fireEvent.click(screen.getByRole('button', { name: 'Open case TR-007' }));
  const dialog = await screen.findByRole('dialog');
  await within(dialog).findByText('SYN-1234', { exact: false });
  return { ...utils, dialog };
};
const row = (dialog: HTMLElement, name: RegExp) => within(dialog).getByRole('group', { name: new RegExp(name.source, 'i') });

afterEach(() => vi.restoreAllMocks());

describe('CaseDialog', () => {
  it('names the scan in the header rather than showing its code', async () => {
    const { dialog } = await open(['readiness:read']);
    const header = within(dialog).getByText('SYN-1234', { exact: false });
    expect(header.textContent).toContain('CT angiography');
    expect(header.textContent).not.toMatch(/\bcta\b/);
  });

  it('lets a nurse check reported items against the original, and only those', async () => {
    const { dialog } = await open(['clinical:read', 'readiness:record', 'readiness:check']);
    expect(within(row(dialog, /eGFR/)).getByRole('button', { name: /Matches original/ })).toBeTruthy();
    expect(within(row(dialog, /eGFR/)).getByRole('button', { name: /Differs/ })).toBeTruthy();
    expect(within(row(dialog, /IV line/)).queryByRole('button', { name: /Matches original/ })).toBeNull();
    expect(within(row(dialog, /eGFR/)).getByText('Reported · not checked')).toBeTruthy();
  });

  it('lets a coordinator add what was reported but not check it', async () => {
    const { dialog } = await open(['clinical:read', 'readiness:record']);
    expect(within(row(dialog, /IV line/)).getByRole('button', { name: /Add/ })).toBeTruthy();
    expect(within(dialog).queryByRole('button', { name: /Matches original/ })).toBeNull();
  });

  it('records a report with its channel and refreshes the card', async () => {
    const after = view({}, view().facts.map((f) => (f.key === 'weight' ? reported(f, { kg: 72 }) : f)));
    const report = vi.spyOn(api, 'reportFact').mockResolvedValue(after);
    const { dialog } = await open(['clinical:read', 'readiness:record']);
    fireEvent.click(within(row(dialog, /weight/)).getByRole('button', { name: /Add/ }));
    fireEvent.change(within(dialog).getByLabelText('Weight (kg)'), { target: { value: '72' } });
    fireEvent.change(within(dialog).getByLabelText('How it was reported'), { target: { value: 'phone' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(report).toHaveBeenCalledWith('transfer', 7, 'weight', { value: { kg: 72 }, channel: 'phone' }));
    expect(await within(row(dialog, /weight/)).findByText('72 kg')).toBeTruthy();
  });

  it('shows the radiologist Acknowledge on a difference and Decide on imaging done elsewhere', async () => {
    const facts = view().facts.map((f) =>
      f.key === 'egfr'
        ? { ...reported(f, { value: 41, test_date: null }), state: 'differs' as const, reported_value: { value: 58, test_date: '15 ธ.ค.' }, needs_ack: true, checked_by: 'Nurse (synthetic)' }
        : f.key === 'outside_imaging'
          ? reported(f, { text: 'CT brain 13:10 (CD)' })
          : f,
    );
    const { dialog } = await open(['clinical:read', 'readiness:record', 'readiness:check', 'clinical:decide'], view({}, facts));
    const egfr = row(dialog, /eGFR/);
    expect(within(egfr).getByText('Differs from original')).toBeTruthy();
    expect(within(egfr).getByText(/reported 58/)).toBeTruthy();
    expect(within(egfr).getByRole('button', { name: /Acknowledge/ })).toBeTruthy();
    expect(within(row(dialog, /imaging done elsewhere/)).getByRole('button', { name: /Decide/ })).toBeTruthy();
  });

  it('never shows a not-known answer as No', async () => {
    const { dialog } = await open(['clinical:read']);
    const allergy = row(dialog, /previous contrast reaction/);
    expect(within(allergy).getByText('Not known')).toBeTruthy();
    expect(within(allergy).queryByText('No')).toBeNull();
    const kidney = row(dialog, /kidney disease/);
    expect(within(kidney).getByText('No')).toBeTruthy();
  });

  it('shows the timeline with happened and entered times, and returns focus to its opener on close', async () => {
    const { dialog, container } = await open(['clinical:read']);
    const timeline = within(dialog).getByRole('list', { name: 'What happened' });
    expect(within(timeline).getByText(/13:55/)).toBeTruthy();
    expect(within(timeline).getByText(/entered 14:02/)).toBeTruthy();
    expect(await axeViolations(container)).toEqual([]);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close dialog' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await waitFor(() => expect(document.activeElement?.textContent).toBe('Open case TR-007'));
  });
});
