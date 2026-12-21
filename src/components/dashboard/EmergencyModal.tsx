import { Brain, CircleAlert, Clock, ShieldCheck, Siren, Sparkles, Users } from 'lucide-react';
import { useMemo, useState } from 'react';
import { previewEmergencyInjection } from '../../data/simulation';
import type { LiveOrchestratorState } from '../../hooks/useSimulation';
import { clock, cn, fixed } from '../../lib/format';
import type { EmergencyType, MachineId } from '../../types';
import { Badge, Button, Modal, Segmented } from '../layout/primitives';

export function EmergencyModal({ open, onClose, live, onConfirm }: { open: boolean; onClose: () => void; live: LiveOrchestratorState; onConfirm: (type: EmergencyType, machine: MachineId, summary: { doorToCT: number; affected: number; avgDelay: number }) => void }) {
  const [type, setType] = useState<EmergencyType>('Code Stroke');
  const [manual, setManual] = useState<MachineId | null>(null);
  // Recompute the what-if every 15 simulated seconds while the dialog is open.
  const tq = Math.floor(live.clock.time * 4) / 4;
  const preview = useMemo(
    () => (open ? previewEmergencyInjection(live.scenario.cohort, live.scenario.config, live.injected, live.result, tq, type) : null),
    [open, live.scenario, live.injected, live.result, tq, type],
  );
  if (!open || !preview) return null;
  const selected = manual ?? preview.recommended;
  const opt = preview.options.find((o) => o.machine === selected)!;

  const close = () => {
    setManual(null);
    onClose();
  };

  return (
    <Modal
      open={open}
      onClose={close}
      wide
      title={
        <div className="flex items-center gap-3">
          <span className="grid h-10 w-10 place-items-center rounded-2xl bg-danger text-white shadow-[0_8px_18px_-8px_rgba(220,38,38,0.7)]">
            <Siren className="h-5 w-5" aria-hidden />
          </span>
          <div>
            <div className="text-[17px] font-semibold tracking-[-0.01em] text-ink">Register emergency — confirm routing</div>
            <div className="num text-[12.5px] text-muted">Patient at ED door at {clock(live.clock.time)} (simulated) · routing preview on the live queue</div>
          </div>
        </div>
      }
      footer={
        <>
          <span className="mr-auto flex items-center gap-1.5 text-[12px] text-muted">
            <ShieldCheck className="h-4 w-4 text-success" aria-hidden />
            Requires your authorization · active scans are never interrupted
          </span>
          <Button variant="secondary" onClick={close}>
            Cancel
          </Button>
          <Button
            variant="danger"
            icon={Siren}
            onClick={() => {
              onConfirm(type, selected, { doorToCT: opt.doorToCT, affected: opt.affected.length, avgDelay: opt.avgDelay });
              setManual(null);
            }}
          >
            Confirm Re-Route (1-Click)
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Segmented
            label="Emergency type"
            value={type}
            onChange={setType}
            options={[
              { value: 'Code Stroke', label: 'Code Stroke', icon: Brain },
              { value: 'Trauma', label: 'Trauma', icon: CircleAlert },
            ]}
          />
          <span className="text-[12.5px] text-muted">{type === 'Code Stroke' ? 'Stroke CT (NCCT + CTA), eGFR waived' : 'Whole-body trauma pan-scan with contrast'}</span>
        </div>

        <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Choose CT machine">
          {preview.options.map((o) => {
            const isSel = o.machine === selected;
            const isRec = o.machine === preview.recommended;
            return (
              <button
                key={o.machine}
                type="button"
                role="radio"
                aria-checked={isSel}
                data-autofocus={isRec ? true : undefined}
                onClick={() => setManual(o.machine)}
                className={cn('rounded-2xl p-4 text-left ring-1 ring-inset transition-all duration-200', isSel ? 'bg-red-50/60 ring-2 ring-danger/60' : 'bg-white ring-black/[0.08] hover:bg-canvas')}
              >
                <div className="flex items-center justify-between">
                  <span className="text-[16px] font-semibold text-ink">{o.machine}</span>
                  {isRec ? (
                    <Badge tone="primary" icon={Sparkles}>
                      AI recommended
                    </Badge>
                  ) : (
                    <Badge tone="neutral">Alternative</Badge>
                  )}
                </div>
                <div className="mt-3 grid grid-cols-2 gap-3">
                  <div>
                    <div className="text-[11px] text-muted">Door-to-CT estimate</div>
                    <div className={cn('num text-[24px] font-semibold leading-tight tracking-[-0.02em]', o.doorToCT <= 5 ? 'text-success' : o.doorToCT <= 12 ? 'text-ink' : 'text-warning')}>
                      {fixed(o.doorToCT)} <span className="text-[13px] font-medium text-muted">min</span>
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-muted">Current scan completes</div>
                    <div className="num text-[15px] font-semibold text-ink">{o.currentScanEnd !== null ? clock(o.currentScanEnd) : 'Room free'}</div>
                    <div className="num text-[11px] text-subtle">{o.currentPatientId ? `${o.currentPatientId} · room ready ${clock(o.roomReadyAt)}` : 'No active scan'}</div>
                  </div>
                  <div>
                    <div className="text-[11px] text-muted">Affected queued patients</div>
                    <div className="num text-[15px] font-semibold text-ink">{o.affected.length}</div>
                  </div>
                  <div>
                    <div className="text-[11px] text-muted">Predicted queue delay</div>
                    <div className="num text-[15px] font-semibold text-ink">
                      +{fixed(o.avgDelay)} <span className="text-[11.5px] font-normal text-muted">avg</span> · +{fixed(o.maxDelay)} <span className="text-[11.5px] font-normal text-muted">max</span>
                    </div>
                  </div>
                </div>
              </button>
            );
          })}
        </div>

        <div className="rounded-2xl bg-canvas p-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-ink">
              <Users className="h-4 w-4 text-muted" aria-hidden />
              Re-timed patients if routed to {selected}
            </div>
            <span className="num text-[12px] text-muted">total queue delay {fixed(opt.totalDelay, 0)} patient-min</span>
          </div>
          {opt.affected.length === 0 ? (
            <p className="mt-2 text-[12.5px] text-muted">No queued patient is delayed — the emergency fits into reserved capacity.</p>
          ) : (
            <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
              {opt.affected.slice(0, 8).map((a) => (
                <li key={a.patientId} className="flex items-center justify-between rounded-lg bg-white px-2.5 py-1.5 text-[12px]">
                  <span className="font-mono font-semibold text-ink">{a.patientId}</span>
                  <span className="num text-muted">
                    new room-in {clock(a.newRoomIn)}
                    {a.movedTo && <span className="ml-1 text-teal">→ {a.movedTo}</span>}
                  </span>
                  <span className="num font-semibold text-warning">+{fixed(a.delay)} min</span>
                </li>
              ))}
            </ul>
          )}
          {opt.affected.length > 8 && <p className="mt-1.5 text-[11.5px] text-subtle">+ {opt.affected.length - 8} more with smaller delays</p>}
        </div>

        <p className="flex items-start gap-2 text-[12px] leading-relaxed text-muted">
          <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
          The emergency enters {selected} as soon as the active patient completes scan and turnover. Dynamic lane splitting may move eligible queued patients to the other scanner. Estimates come from re-running the synthetic simulation — they are not clinical guarantees.
        </p>
      </div>
    </Modal>
  );
}
