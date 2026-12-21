// Printable list for when the system is down: each room's approved queue in order and the patients on their way,
// built only from the last snapshot this browser received (so it still prints when the server is unreachable).
// Blank columns are filled in by hand; the stamp says how old the information is.
import type { EmergencySnapshot, QueueItem, Snapshot, TransferSnapshot } from '../../api/types';
import { useT } from '../../i18n';
import { EMERGENCY_LABEL } from '../../lib/backendView';
import { clock } from '../../lib/format';

const INCOMING: TransferSnapshot['status'][] = ['requested', 'accepted', 'patient_ready', 'departed'];

function readinessWords(e: EmergencySnapshot, t: ReturnType<typeof useT>['t']): string {
  const items = e.readiness ?? [];
  if (!items.length) return '—';
  const ready = items.filter((r) => r.state === 'done' || r.state === 'ready' || r.state === 'waived' || r.state === 'not_needed').length;
  const notAwaited = items.filter((r) => r.state === 'not_awaited').length;
  const waiting = items.length - ready - notAwaited;
  return t('dt.readiness', { ready, notAwaited, waiting });
}

const cell = 'border border-black/40 px-1.5 py-1 align-top';
const blank = `${cell} min-w-[5.5rem]`;

export function DowntimeSheet({ snapshot, printedAt }: { snapshot: Snapshot; printedAt: string }) {
  const { t } = useT();
  const incomingTransfers = snapshot.transfers.filter((tr) => INCOMING.includes(tr.status));
  const incomingEmergencies = snapshot.emergencies.filter((e) => e.prealert && e.arrived == null && e.status !== 'cancelled' && e.status !== 'completed');
  const byStart = (a: QueueItem, b: QueueItem) => a.position - b.position;

  return (
    <div className="downtime-sheet bg-white p-4 text-[12px] leading-snug text-black">
      <header className="mb-3 border-b-2 border-black pb-2">
        <h1 className="text-[18px] font-bold">{t('dt.title')}</h1>
        <p className="mt-0.5 font-semibold">
          {t('dt.asOf', { time: snapshot.clock.label, day: snapshot.clock.service_day, version: snapshot.schedule.active_version })}
        </p>
        <p className="mt-0.5">
          {t('dt.printed', { time: printedAt })} · {t('dt.synthetic')}
        </p>
      </header>

      {snapshot.machines.map((m) => {
        const rows = [...(snapshot.queue[m.id] ?? [])].sort(byStart);
        const caption = t('dt.room', { room: m.name ?? m.id });
        return (
          <section key={m.id} className="mb-4 break-inside-avoid">
            <table className="w-full border-collapse" aria-label={caption}>
              <caption className="mb-1 text-left text-[14px] font-bold">{caption}</caption>
              <thead>
                <tr>
                  {(['dt.col.pos', 'dt.col.patient', 'dt.col.exam', 'dt.col.contrast', 'dt.col.planned', 'dt.col.arrived', 'dt.col.scanStart', 'dt.col.initials'] as const).map((k) => (
                    <th key={k} scope="col" className={`${cell} text-left`}>
                      {t(k)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={8} className={cell}>
                      {t('dt.noQueue')}
                    </td>
                  </tr>
                )}
                {rows.map((r) => {
                  const start = r.planned_start ?? r.projected_start;
                  return (
                    <tr key={r.exam_id}>
                      <td className={cell}>{r.position}</td>
                      <td className={`${cell} font-mono`}>{r.pseudo_id}</td>
                      <td className={cell}>{r.protocol_label}</td>
                      <td className={cell}>{r.contrast ? t('dt.yes') : t('dt.no')}</td>
                      <td className={cell}>{start != null ? clock(start) : '—'}</td>
                      <td className={blank} />
                      <td className={blank} />
                      <td className={blank} />
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
        );
      })}

      <section className="break-inside-avoid">
        <table className="w-full border-collapse" aria-label={t('dt.incoming')}>
          <caption className="mb-1 text-left text-[14px] font-bold">{t('dt.incoming')}</caption>
          <thead>
            <tr>
              {(['dt.col.code', 'dt.col.from', 'dt.col.exam', 'dt.col.eta', 'dt.col.readiness', 'dt.col.arrived', 'dt.col.initials'] as const).map((k) => (
                <th key={k} scope="col" className={`${cell} text-left`}>
                  {t(k)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {incomingTransfers.length + incomingEmergencies.length === 0 && (
              <tr>
                <td colSpan={7} className={cell}>
                  {t('dt.noIncoming')}
                </td>
              </tr>
            )}
            {incomingTransfers.map((tr) => {
              const eta = tr.manual_eta ?? tr.eta;
              return (
                <tr key={`tr-${tr.id}`}>
                  <td className={`${cell} font-mono`}>{tr.code}</td>
                  <td className={cell}>{tr.referring.name}</td>
                  <td className={cell}>{tr.protocol.toUpperCase()}</td>
                  <td className={cell}>{eta != null ? `${clock(eta)} (${tr.manual_eta != null ? t('dt.etaStaff') : t('dt.etaEstimated')})` : t('dt.etaUnknown')}</td>
                  <td className={cell}>—</td>
                  <td className={blank} />
                  <td className={blank} />
                </tr>
              );
            })}
            {incomingEmergencies.map((e) => (
              <tr key={`em-${e.id}`}>
                <td className={`${cell} font-mono`}>{e.code}</td>
                <td className={cell}>{e.source === 'referral' ? t('dt.fromReferral') : t('dt.fromAmbulance')}</td>
                <td className={cell}>{EMERGENCY_LABEL[e.type]}</td>
                <td className={cell}>{e.expected_door != null ? `${clock(e.expected_door)} (${t('dt.etaStaff')})` : t('dt.etaUnknown')}</td>
                <td className={cell}>{readinessWords(e, t)}</td>
                <td className={blank} />
                <td className={blank} />
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
