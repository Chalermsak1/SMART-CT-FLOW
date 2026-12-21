import { BellRing, Loader, Pause, Play, Plus, RotateCcw, ServerCrash, ShieldCheck, StepForward } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { ApiError, api } from '../../api/client';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import { BACKEND_SPEEDS, toSimEvents, useSimMinute } from '../../lib/backendView';
import { CLINICAL } from '../../lib/build';
import { clockSec, cn } from '../../lib/format';
import { EventLog } from '../dashboard/EventLog';
import { Badge, Button, Card, Segmented, SyntheticTag } from '../layout/primitives';
import type { Tone } from '../layout/primitives';
import { BackendEmergencyModal } from './BackendEmergencyModal';
import { BackendMachineCard } from './BackendMachineCard';
import { EmergencyBoard } from './EmergencyBoard';
import { DepartmentRulesPanel } from './DepartmentRulesPanel';
import { CaseProvider } from './CaseDialog';
import { ApprovalMeasuresPanel } from './ApprovalMeasuresPanel';
import { ReferralMeasuresPanel } from './ReferralMeasuresPanel';
import { ApprovalsPanel, BackendKpis, BackendPrepPanel, BackendTransferPanel } from './BackendPanels';

const SCENARIO_LABEL: Record<string, string> = {
  normal: 'Normal day',
  high_volume: 'High volume',
  uneven: 'Uneven arrivals',
  emergency_case1: 'Emergency · Case 1',
  emergency_case2: 'Emergency · Case 2',
  multi_emergency: 'Multiple emergencies',
  delayed_transfer: 'Delayed transfer',
  machine_downtime: 'Machine downtime',
  shadow: 'Shadow mode',
};

function NeedsYouNowStrip({
  roleTitle,
  summary,
  tone = 'primary',
  urgent = false,
  children,
}: {
  roleTitle: string;
  summary: string;
  tone?: Tone;
  urgent?: boolean;
  children: ReactNode;
}) {
  const { t } = useT();
  return (
    <section
      aria-labelledby="needs-you-now-title"
      className={cn(
        'rounded-[24px] p-3 sm:p-4 ring-1 ring-inset',
        urgent ? 'bg-amber-50/75 ring-amber-500/30' : 'bg-primary/[0.04] ring-primary/15',
      )}
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 px-1">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="needs-you-now-title" className={cn('inline-flex items-center gap-1.5 text-[12px] font-bold uppercase tracking-[0.07em]', urgent ? 'text-amber-900' : 'text-primary-strong')}>
            <BellRing className="h-3.5 w-3.5" aria-hidden />
            {t('needs.title')}
          </h2>
          <span className="text-[12.5px] font-medium text-ink-2">· {roleTitle}</span>
        </div>
        <Badge tone={tone}>{summary}</Badge>
      </div>
      {children}
    </section>
  );
}

/** The live view, with "Open case" available on every referral and emergency. */
export function BackendLive() {
  return (
    <CaseProvider>
      <LiveView />
    </CaseProvider>
  );
}

function LiveView() {
  const be = useBackend();
  const toast = useToast();
  const { t: tr } = useT();
  const snap = be.snapshot;
  const t = useSimMinute(snap, be.receivedAt);
  const [modal, setModal] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [scenarios, setScenarios] = useState<Record<string, { description: string; patients: number }>>({});
  const [scenarioPick, setScenario] = useState<string | null>(null);
  const scenario = scenarioPick ?? snap?.clock.scenario ?? 'normal';
  const canControl = !CLINICAL && be.can('simulation:control');
  const events = useMemo(() => (snap ? toSimEvents(snap.events) : []), [snap]);

  useEffect(() => {
    api.scenarios().then(setScenarios, () => undefined);
  }, []);

  const control = async (label: string, fn: () => Promise<unknown>, done?: string) => {
    setBusy(label);
    try {
      await fn();
      await be.refresh();
      if (done) toast.push({ tone: 'info', title: done });
    } catch (e) {
      toast.push({ tone: 'warning', title: tr('live.failed', { action: label }), message: e instanceof ApiError ? e.message : tr('live.unexpected') });
    } finally {
      setBusy(null);
    }
  };

  if (!snap)
    return (
      <Card className="flex flex-col items-center justify-center gap-3 p-16 text-center">
        {be.error ? <ServerCrash className="h-7 w-7 text-warning" aria-hidden /> : <Loader className="h-6 w-6 animate-spin text-primary" aria-hidden />}
        <div className="text-[15px] font-semibold text-ink">{be.error ? tr('live.cannotLoad') : tr('live.loading')}</div>
        {be.error && <p className="max-w-md text-[13px] text-muted">{be.error}</p>}
        {be.error && (
          <div className="flex gap-2">
            <Button variant="primary" onClick={() => void be.refresh()}>
              {tr('live.retry')}
            </Button>
            {!CLINICAL && (
              <Button variant="secondary" onClick={be.useDemo}>
                {tr('live.useDemo')}
              </Button>
            )}
          </div>
        )}
      </Card>
    );

  const c = snap.clock;
  const isReferring = be.user?.hospital_role === 'referring' || snap.scope === 'referring';
  const role = be.user?.role;

  // PDPA minimum-necessary view: a referring-hospital coordinator (e.g. Hospital A) only sees
  // their own hospital's referrals and status — never Hospital B's internal CT queue or patients.
  if (isReferring) {
    const activeOwn = snap.transfers.filter((tr) => tr.status !== 'scanned' && tr.status !== 'cancelled').length;
    const summary = activeOwn === 0 ? tr('needs.noReferrals') : activeOwn === 1 ? tr('needs.activeReferralOne') : tr('needs.activeReferrals', { n: activeOwn });
    return (
      <div className="space-y-5">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[24px] font-semibold tracking-[-0.025em] text-ink sm:text-[26px]">{tr('referring.title')}</h1>
              <SyntheticTag>{tr('referring.only', { hospital: be.user?.hospital ?? tr('referring.hospital') })}</SyntheticTag>
            </div>
            <p className="mt-0.5 text-[13.5px] text-muted">
              {tr('referring.subtitle', { day: c.service_day, hospital: be.user?.hospital ?? tr('referring.yourHospital') })}
            </p>
          </div>
        </div>

        {(be.socket !== 'open' || be.error) && (
          <div role="status" className="flex flex-wrap items-center gap-2 rounded-2xl bg-amber-50 px-4 py-2.5 text-[12.5px] text-amber-900 ring-1 ring-inset ring-amber-600/15">
            <ServerCrash className="h-4 w-4" aria-hidden />
            {be.error ? tr('live.unreachable', { label: c.label }) : tr('live.channel', { state: be.socket })}
            {!CLINICAL && (
              <button type="button" className="ml-auto font-semibold underline-offset-2 hover:underline" onClick={be.useDemo}>
                {tr('live.switchDemo')}
              </button>
            )}
          </div>
        )}

        <div className="flex items-start gap-2.5 rounded-2xl bg-canvas px-4 py-3 text-[12.5px] text-ink-2 ring-1 ring-inset ring-black/[0.06]">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden />
          <span>{tr('referring.privacy')}</span>
        </div>

        <NeedsYouNowStrip roleTitle={tr('needs.yourReferrals')} summary={summary} tone={activeOwn > 0 ? 'primary' : 'neutral'}>
          <BackendTransferPanel snap={snap} t={t} />
        </NeedsYouNowStrip>

        <EventLog events={events} t={t + 1} subtitle={tr('referring.events')} />
      </div>
    );
  }

  // Decide which panel belongs in the "Needs you now" strip at the top for the signed-in role.
  // The promoted panel is reused here (never duplicated), and the full department view stays below it.
  type TopFocus = 'approvals' | 'prep' | 'transfers' | 'emergencies' | null;
  const topFocus: TopFocus = be.can('scheduler:approve')
    ? 'approvals'
    : role === 'nurse'
      ? 'prep'
      : role === 'transfer_coordinator'
        ? 'transfers'
        : role === 'er_staff'
          ? 'emergencies'
          : null;

  const pendingCount = snap.schedule.pending.length;
  const prepCount = snap.prep.upcoming.length;
  const busyBays = snap.prep.bays.filter((b) => b.exam_id !== null).length;
  const requestedTransfers = snap.transfers.filter((tr) => tr.status === 'requested').length;
  const activeTransfers = snap.transfers.filter((tr) => tr.status !== 'scanned' && tr.status !== 'cancelled').length;
  const activeEmergencies = snap.emergencies.filter((e) => ['received', 'proposed', 'approved', 'rejected', 'in_scan'].includes(e.status)).length;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[24px] font-semibold tracking-[-0.025em] text-ink sm:text-[26px]">{tr('live.title')}</h1>
            <SyntheticTag>
              Server · {SCENARIO_LABEL[c.scenario] ?? c.scenario} · seed {c.seed}
            </SyntheticTag>
          </div>
          <p className="mt-0.5 text-[13.5px] text-muted">
            {tr('live.subtitle', { day: c.service_day, patients: snap.kpis.total_scheduled, rooms: snap.machines.length, version: snap.schedule.active_version })}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canControl && (
            <div className="flex flex-wrap items-center gap-2 rounded-[13px] bg-white px-2 py-1.5 shadow-(--shadow-card) ring-1 ring-black/[0.05]">
              <Button size="sm" variant={c.running ? 'secondary' : 'primary'} icon={c.running ? Pause : Play} disabled={!!busy} onClick={() => void control(c.running ? 'Pause' : 'Resume', c.running ? api.simPause : api.simStart)} ariaLabel={c.running ? 'Pause simulation' : 'Resume simulation'}>
                {c.running ? 'Pause' : 'Resume'}
              </Button>
              <span className="num w-[74px] text-center text-[14px] font-semibold text-ink" aria-live="off">
                {clockSec(t)}
              </span>
              <Segmented size="sm" label="Simulation speed" value={c.speed} onChange={(v) => void control('Speed', () => api.simSpeed(v))} options={BACKEND_SPEEDS.map((s) => ({ value: s.speed, label: s.label }))} />
              <Button size="sm" variant="ghost" icon={StepForward} disabled={!!busy} onClick={() => void control('Advance', () => api.simAdvance(5))} title="Advance 5 simulated minutes">
                +5 min
              </Button>
              <select
                aria-label="Scenario"
                value={scenario}
                onChange={(e) => setScenario(e.target.value)}
                className="h-8 rounded-[9px] bg-black/[0.04] px-2 text-[12.5px] font-medium text-ink outline-none focus:ring-2 focus:ring-primary/40"
                title={scenarios[scenario]?.description}
              >
                {(Object.keys(scenarios).length ? Object.keys(scenarios) : Object.keys(SCENARIO_LABEL)).map((k) => (
                  <option key={k} value={k}>
                    {SCENARIO_LABEL[k] ?? k}
                  </option>
                ))}
              </select>
              <Button size="sm" variant="ghost" icon={busy === 'Reset' ? Loader : RotateCcw} disabled={!!busy} onClick={() => void control('Reset', () => api.simReset(scenario), `Scenario “${SCENARIO_LABEL[scenario] ?? scenario}” loaded`).then(() => setScenario(null))}>
                Reset
              </Button>
            </div>
          )}
          <Button variant="danger" size="lg" icon={Plus} onClick={() => setModal(true)} disabled={!be.can('emergency:create')} title={be.can('emergency:create') ? undefined : tr('live.cannotRegister')}>
            {tr('live.registerEmergency')}
          </Button>
        </div>
      </div>

      {(be.socket !== 'open' || be.error) && (
        <div role="status" className="flex flex-wrap items-center gap-2 rounded-2xl bg-amber-50 px-4 py-2.5 text-[12.5px] text-amber-900 ring-1 ring-inset ring-amber-600/15">
          <ServerCrash className="h-4 w-4" aria-hidden />
          {be.error ? tr('live.unreachable', { label: c.label }) : tr('live.channel', { state: be.socket })}
          {!CLINICAL && (
            <button type="button" className="ml-auto font-semibold underline-offset-2 hover:underline" onClick={be.useDemo}>
              {tr('live.switchDemo')}
            </button>
          )}
        </div>
      )}

      {topFocus === 'approvals' && (
        <NeedsYouNowStrip
          roleTitle={tr('needs.decisionsTitle')}
          summary={pendingCount === 0 ? tr('needs.noDecisions') : pendingCount === 1 ? tr('needs.decision') : tr('needs.decisionsWaiting', { n: pendingCount })}
          tone={pendingCount > 0 ? 'warning' : 'success'}
          urgent={pendingCount > 0}
        >
          <ApprovalsPanel snap={snap} />
        </NeedsYouNowStrip>
      )}
      {topFocus === 'prep' && (
        <NeedsYouNowStrip
          roleTitle={tr('needs.prepTitle')}
          summary={prepCount === 0 ? tr('needs.noPrep') : tr(prepCount === 1 ? 'needs.prepOne' : 'needs.prep', { n: prepCount, busy: busyBays, bays: snap.prep.bays.length })}
          tone={prepCount > 0 ? 'teal' : 'neutral'}
        >
          <BackendPrepPanel snap={snap} t={t} />
        </NeedsYouNowStrip>
      )}
      {topFocus === 'transfers' && (
        <NeedsYouNowStrip
          roleTitle={tr('needs.referralsTitle')}
          summary={
            requestedTransfers > 0
              ? tr(requestedTransfers === 1 ? 'needs.toAcceptOne' : 'needs.toAccept', { n: requestedTransfers })
              : activeTransfers > 0
                ? tr(activeTransfers === 1 ? 'needs.activeTransferOne' : 'needs.activeTransfers', { n: activeTransfers })
                : tr('needs.noReferrals')
          }
          tone={requestedTransfers > 0 ? 'warning' : 'primary'}
          urgent={requestedTransfers > 0}
        >
          <BackendTransferPanel snap={snap} t={t} />
        </NeedsYouNowStrip>
      )}
      {topFocus === 'emergencies' && (
        <NeedsYouNowStrip
          roleTitle={tr('needs.emergenciesTitle')}
          summary={activeEmergencies === 0 ? tr('needs.noEmergencies') : tr(activeEmergencies === 1 ? 'needs.emergencyOne' : 'needs.emergencies', { n: activeEmergencies })}
          tone={activeEmergencies > 0 ? 'danger' : 'neutral'}
          urgent={activeEmergencies > 0}
        >
          <EmergencyBoard snap={snap} t={t} />
        </NeedsYouNowStrip>
      )}

      <BackendKpis k={snap.kpis} />

      <div className="grid gap-5 lg:grid-cols-2">
        {snap.machines.map((m) => (
          <BackendMachineCard key={m.id} m={m} queue={snap.queue[m.id] ?? []} utilization={snap.kpis.utilization[m.id] ?? 0} t={t} dicom={snap.dicom} />
        ))}
      </div>

      {topFocus !== 'emergencies' && <EmergencyBoard snap={snap} t={t} />}

      {topFocus === 'approvals' && (
        <>
          <div className="grid gap-5 lg:grid-cols-12">
            <div className="min-w-0 lg:col-span-5">
              <BackendPrepPanel snap={snap} t={t} />
            </div>
            <div className="min-w-0 lg:col-span-7">
              <BackendTransferPanel snap={snap} t={t} />
            </div>
          </div>
          <EventLog events={events} t={t + 1} subtitle={tr('live.eventsSubtitle')} />
        </>
      )}

      {topFocus === 'prep' && (
        <>
          <div className="grid gap-5 lg:grid-cols-12">
            <div className="min-w-0 lg:col-span-5">
              <ApprovalsPanel snap={snap} />
            </div>
            <div className="min-w-0 lg:col-span-7">
              <BackendTransferPanel snap={snap} t={t} />
            </div>
          </div>
          <EventLog events={events} t={t + 1} subtitle={tr('live.eventsSubtitle')} />
        </>
      )}

      {topFocus === 'transfers' && (
        <>
          <div className="grid gap-5 lg:grid-cols-12">
            <div className="min-w-0 lg:col-span-5">
              <ApprovalsPanel snap={snap} />
            </div>
            <div className="min-w-0 lg:col-span-7">
              <BackendPrepPanel snap={snap} t={t} />
            </div>
          </div>
          <EventLog events={events} t={t + 1} subtitle={tr('live.eventsSubtitle')} />
        </>
      )}

      {(topFocus === 'emergencies' || topFocus === null) && (
        <>
          <div className="grid gap-5 lg:grid-cols-12">
            <div className="min-w-0 lg:col-span-5">
              <ApprovalsPanel snap={snap} />
            </div>
            <div className="min-w-0 lg:col-span-7">
              <BackendTransferPanel snap={snap} t={t} />
            </div>
          </div>

          <div className="grid gap-5 lg:grid-cols-12">
            <div className="min-w-0 lg:col-span-5">
              <BackendPrepPanel snap={snap} t={t} />
            </div>
            <div className="min-w-0 lg:col-span-7">
              <EventLog events={events} t={t + 1} subtitle={tr('live.eventsSubtitle')} />
            </div>
          </div>
        </>
      )}

      {be.can('analytics:run') && (
        <details className="rounded-2xl bg-white shadow-(--shadow-card) ring-1 ring-black/[0.05]">
          <summary className="cursor-pointer rounded-2xl px-5 py-3 text-[13.5px] font-semibold text-ink">{tr('meas.show')}</summary>
          <div className="px-1 pb-1">
            <ReferralMeasuresPanel />
          </div>
        </details>
      )}

      {be.can('analytics:run') && (
        <details className="rounded-2xl bg-white shadow-(--shadow-card) ring-1 ring-black/[0.05]">
          <summary className="cursor-pointer rounded-2xl px-5 py-3 text-[13.5px] font-semibold text-ink">{tr('am.show')}</summary>
          <div className="px-1 pb-1">
            <ApprovalMeasuresPanel />
          </div>
        </details>
      )}

      {be.can('department:settings') && (
        <details className="rounded-2xl bg-white shadow-(--shadow-card) ring-1 ring-black/[0.05]">
          <summary className="cursor-pointer rounded-2xl px-5 py-3 text-[13.5px] font-semibold text-ink">{tr('rules.show')}</summary>
          <div className="px-1 pb-1">
            <DepartmentRulesPanel />
          </div>
        </details>
      )}

      <BackendEmergencyModal open={modal} onClose={() => setModal(false)} />
    </div>
  );
}
