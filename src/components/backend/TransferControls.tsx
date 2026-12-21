import { Ambulance, ClipboardPaste, Clock, DoorOpen, FileText, MessageSquareShare, Navigation, Send, Stethoscope, TrafficCone, UserCheck, XCircle } from 'lucide-react';
import { useEffect, useId, useState } from 'react';
import { ApiError, api, newIdempotencyKey } from '../../api/client';
import type { AcceptanceChannel, HospitalInfo, TransferCreateBody, TransferSnapshot } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { useT } from '../../i18n';
import { clock } from '../../lib/format';
import { Button, Modal, Toggle } from '../layout/primitives';
import { useCase } from './caseContext';
import { PasteReplyDialog, SendMessageDialog } from './ReferralMessageDialogs';

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');

const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40';

/** Parse HH:MM into minutes since midnight (0..1439). Blank returns undefined; invalid returns NaN. */
function parseClockInput(raw: string): number | undefined {
  const s = raw.trim();
  if (!s) return undefined;
  const m = /^(\d{1,2}):(\d{2})$/.exec(s);
  if (!m) return Number.NaN;
  const hh = Number(m[1]);
  const mm = Number(m[2]);
  if (hh < 0 || hh > 23 || mm < 0 || mm > 59) return Number.NaN;
  return hh * 60 + mm;
}

type DirectAction = 'ready' | 'depart' | 'arrive' | 'traffic';
type OpenForm = 'accept' | 'eta' | 'cancel' | null;

const DIRECT_DONE: Record<DirectAction, { tone: 'success' | 'info' | 'warning'; title: (code: string) => string; message: string }> = {
  ready: { tone: 'info', title: (c) => `${c}: patient ready`, message: 'Referring hospital reports the patient ready for transport.' },
  depart: { tone: 'info', title: (c) => `${c}: ambulance departed`, message: 'Departure recorded; arrival and CT-ready times update live.' },
  arrive: { tone: 'success', title: (c) => `${c}: arrived at receiving hospital`, message: 'Actual arrival recorded; handover and CT preparation started.' },
  traffic: { tone: 'warning', title: (c) => `${c}: +10 min traffic delay reported`, message: 'Arrival time, CT-ready time and reserved slot updated; staff notified.' },
};

const ETA_PRESETS = [15, 30, 45, 60];

/** Status- and hospital-appropriate workflow controls for one transfer. */
export function TransferActions({ tr, nowMinute }: { tr: TransferSnapshot; nowMinute?: number }) {
  const be = useBackend();
  const caseApi = useCase();
  const [dialog, setDialog] = useState<'send' | 'paste' | null>(null);
  const { t: T } = useT();
  const toast = useToast();
  const ids = {
    phys: useId(),
    chan: useId(),
    hap: useId(),
    eta: useId(),
    etaNote: useId(),
    cancel: useId(),
  };
  const scope = `${tr.id}:${tr.status}`;
  const [busy, setBusy] = useState(false);
  const [scoped, setScoped] = useState<{
    scope: string;
    form: OpenForm;
    backdateOpen: boolean;
    happenedClock: string;
    localErr: string | null;
  }>({ scope, form: null, backdateOpen: false, happenedClock: '', localErr: null });
  const cur = scoped.scope === scope ? scoped : { scope, form: null as OpenForm, backdateOpen: false, happenedClock: '', localErr: null as string | null };
  const form = cur.form;
  const backdateOpen = cur.backdateOpen;
  const happenedClock = cur.happenedClock;
  const localErr = cur.localErr;
  const patch = (next: Partial<typeof cur>) => setScoped((prev) => ({ ...(prev.scope === scope ? prev : cur), ...next, scope }));
  const setForm = (v: OpenForm) => patch({ form: v });
  const setBackdateOpen = (v: boolean) => patch({ backdateOpen: v });
  const setHappenedClock = (v: string) => patch({ happenedClock: v });
  const setLocalErr = (v: string | null) => patch({ localErr: v });

  const [physician, setPhysician] = useState('');
  const [channel, setChannel] = useState<AcceptanceChannel>('phone');
  const [etaMin, setEtaMin] = useState(25);
  const [etaNote, setEtaNote] = useState('');
  const [cancelReason, setCancelReason] = useState('');

  const isReferring = be.user?.hospital_role === 'referring';
  const isReceiving = be.user?.hospital_role ? be.user.hospital_role === 'receiving' : !isReferring;
  const canWriteTransfers = be.can('transfers:write');
  const canAccept = isReceiving && (canWriteTransfers || be.can('exams:priority'));
  const canArrive = isReceiving && (canWriteTransfers || be.can('emergency:create') || be.can('queue:operate'));
  const canEta = canWriteTransfers || (isReceiving && be.can('emergency:create'));
  const canCancel = canWriteTransfers || (isReceiving && (be.can('emergency:create') || be.can('exams:write')));

  // The message out and the reply in: receiving-hospital staff, once accepted and until the patient has arrived.
  const canMessage = isReceiving && canWriteTransfers && ['accepted', 'patient_ready', 'departed', 'arrived'].includes(tr.status);

  if (!canAccept && !canWriteTransfers && !canArrive && !canEta && !canCancel) return null;

  const now = nowMinute ?? be.snapshot?.clock.minute;
  const placeholderClock = now != null ? clock(now) : '10:00';

  const readHappenedMin = (): number | undefined | null => {
    const parsed = parseClockInput(happenedClock);
    if (parsed !== undefined && Number.isNaN(parsed)) {
      setLocalErr('Enter happened-at time as HH:MM (e.g. 10:15), or leave blank for current clock.');
      return null;
    }
    if (parsed !== undefined && now != null && parsed > now + 0.01) {
      setLocalErr(`Happened-at time (${happenedClock}) cannot be later than current clock (${clock(now)}).`);
      return null;
    }
    return parsed;
  };

  const runDirect = async (what: DirectAction) => {
    setLocalErr(null);
    const hap = what === 'traffic' ? undefined : readHappenedMin();
    if (hap === null) return;
    setBusy(true);
    try {
      const timeBody = hap !== undefined ? { happened_at_minute: hap } : undefined;
      if (what === 'ready') await api.transferPatientReady(tr.id, timeBody);
      else if (what === 'depart') await api.departTransfer(tr.id, timeBody);
      else if (what === 'arrive') await api.arriveTransfer(tr.id, timeBody);
      else await api.reportTraffic(tr.id, 10);
      const d = DIRECT_DONE[what];
      toast.push({ tone: d.tone, title: d.title(tr.code), message: d.message });
      setHappenedClock('');
      setBackdateOpen(false);
      await be.refresh();
    } catch (e) {
      toast.push({ tone: 'warning', title: T('tc.failed'), message: errText(e) });
    } finally {
      setBusy(false);
    }
  };

  const submitAccept = async () => {
    setLocalErr(null);
    if (physician.trim().length < 2) {
      setLocalErr('Enter the name of the deciding physician at the receiving hospital.');
      return;
    }
    const hap = readHappenedMin();
    if (hap === null) return;
    setBusy(true);
    try {
      await api.acceptTransfer(tr.id, {
        accepting_physician: physician.trim(),
        channel,
        ...(hap !== undefined ? { happened_at_minute: hap } : {}),
      });
      toast.push({
        tone: 'success',
        title: `${tr.code} accepted`,
        message: `Accepted by ${physician.trim()} — CT slot proposal queued for review.`,
      });
      setForm(null);
      setPhysician('');
      setHappenedClock('');
      await be.refresh();
    } catch (e) {
      setLocalErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const submitEta = async () => {
    setLocalErr(null);
    if (!(etaMin > 0 && etaMin <= 720)) {
      setLocalErr('Expected arrival must be between 1 and 720 minutes.');
      return;
    }
    const hap = readHappenedMin();
    if (hap === null) return;
    setBusy(true);
    try {
      await api.updateTransferEta(tr.id, {
        eta_min: etaMin,
        note: etaNote.trim() || undefined,
        ...(hap !== undefined ? { happened_at_minute: hap } : {}),
      });
      toast.push({
        tone: 'info',
        title: `${tr.code} ETA updated`,
        message: `Expected arrival in ${etaMin} min${now != null ? ` (~${clock(now + etaMin)})` : ''}.`,
      });
      setForm(null);
      setEtaNote('');
      setHappenedClock('');
      await be.refresh();
    } catch (e) {
      setLocalErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const submitCancel = async () => {
    setLocalErr(null);
    if (cancelReason.trim().length < 3) {
      setLocalErr('Enter a reason for cancelling the transfer (at least 3 characters).');
      return;
    }
    const hap = readHappenedMin();
    if (hap === null) return;
    setBusy(true);
    try {
      await api.cancelTransfer(tr.id, {
        reason: cancelReason.trim(),
        ...(hap !== undefined ? { happened_at_minute: hap } : {}),
      });
      toast.push({
        tone: 'info',
        title: `${tr.code} cancelled`,
        message: `${cancelReason.trim()} — any reserved CT slot was released.`,
      });
      setForm(null);
      setCancelReason('');
      setHappenedClock('');
      await be.refresh();
    } catch (e) {
      setLocalErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const s = tr.status;
  if (s === 'scanned' || s === 'cancelled') return null;
  const preArrival = s === 'requested' || s === 'accepted' || s === 'patient_ready' || s === 'departed';
  const canMarkArrivedNow = (s === 'accepted' || s === 'patient_ready' || s === 'departed') && canArrive;

  return (
    <div className="space-y-2">
      {dialog === 'send' && <SendMessageDialog tr={tr} open onClose={() => setDialog(null)} />}
      {dialog === 'paste' && <PasteReplyDialog tr={tr} open onClose={() => setDialog(null)} />}
      {!form && (
        <>
          <div className="flex flex-wrap gap-1.5">
            {caseApi && isReceiving && be.can('clinical:read') && (
              <Button size="sm" variant="ghost" icon={FileText} ariaLabel={T('case.openNamed', { code: tr.code })} onClick={() => caseApi.openCase('transfer', tr.id)}>
                {T('case.open')}
              </Button>
            )}
            {canMessage && (
              <Button size="sm" variant="secondary" icon={MessageSquareShare} onClick={() => setDialog('send')} disabled={busy}>
                {T('msg.send')}
              </Button>
            )}
            {canMessage && (
              <Button size="sm" variant="secondary" icon={ClipboardPaste} onClick={() => setDialog('paste')} disabled={busy}>
                {T('msg.paste')}
              </Button>
            )}
            {s === 'requested' && canAccept && (
              <Button size="sm" variant="primary" icon={Stethoscope} onClick={() => (setForm('accept'), setLocalErr(null))} disabled={busy}>
                {T('tc.accept')}
              </Button>
            )}
            {s === 'accepted' && canWriteTransfers && (
              <Button size="sm" variant="secondary" icon={UserCheck} onClick={() => void runDirect('ready')} disabled={busy}>
                {T('tc.patientReady')}
              </Button>
            )}
            {(s === 'accepted' || s === 'patient_ready') && canWriteTransfers && (
              <Button size="sm" variant="primary" icon={Navigation} onClick={() => void runDirect('depart')} disabled={busy}>
                {T('tc.departed')}
              </Button>
            )}
            {canMarkArrivedNow && (
              <Button size="sm" variant="secondary" icon={DoorOpen} onClick={() => void runDirect('arrive')} disabled={busy}>
                {T('tc.markArrived')}
              </Button>
            )}
            {preArrival && canEta && (
              <Button
                size="sm"
                variant="secondary"
                icon={Clock}
                onClick={() => {
                  const curEta = tr.eta != null && now != null ? Math.max(5, Math.round(tr.eta - now)) : 25;
                  setEtaMin(curEta);
                  setForm('eta');
                  setLocalErr(null);
                }}
                disabled={busy}
              >
                {T('tc.updateEta')}
              </Button>
            )}
            {s === 'departed' && canWriteTransfers && (
              <Button size="sm" variant="ghost" icon={TrafficCone} onClick={() => void runDirect('traffic')} disabled={busy}>
                Report +10 min delay
              </Button>
            )}
            {canCancel && (
              <Button size="sm" variant="ghost" icon={XCircle} onClick={() => (setForm('cancel'), setLocalErr(null))} disabled={busy}>
                {T('tc.cancelTransfer')}
              </Button>
            )}
          </div>

          {((s === 'accepted' && canWriteTransfers) || ((s === 'accepted' || s === 'patient_ready') && canWriteTransfers) || canMarkArrivedNow) && (
            <div className="text-[11.5px] text-muted">
              {!backdateOpen ? (
                <button type="button" onClick={() => setBackdateOpen(true)} className="inline-flex items-center gap-1 font-medium text-muted underline-offset-2 hover:text-ink hover:underline">
                  <Clock className="h-3 w-3" aria-hidden /> Record an earlier happened-at time
                </button>
              ) : (
                <div className="flex flex-wrap items-center gap-2 rounded-xl bg-canvas px-2.5 py-1.5">
                  <label htmlFor={ids.hap} className="font-medium text-ink-2">
                    Happened at (HH:MM)
                  </label>
                  <input
                    id={ids.hap}
                    type="text"
                    inputMode="numeric"
                    placeholder={placeholderClock}
                    value={happenedClock}
                    onChange={(e) => setHappenedClock(e.target.value)}
                    className="h-7 w-20 rounded-md border border-black/10 bg-white px-2 font-mono text-[12px] text-ink outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                  />
                  <span className="text-[11px] text-subtle">Recorded at {placeholderClock}</span>
                  <button type="button" onClick={() => (setBackdateOpen(false), setHappenedClock(''), setLocalErr(null))} className="ml-auto text-[11px] font-medium text-muted hover:text-ink">
                    {T('tc.clear')}
                  </button>
                </div>
              )}
            </div>
          )}
        </>
      )}

      {form === 'accept' && (
        <div className="space-y-2 rounded-xl border border-primary/20 bg-primary/[0.03] p-3" role="group" aria-label="Record referral acceptance">
          <div className="text-[12px] font-semibold text-ink">Accept referral at receiving hospital</div>
          <div>
            <label htmlFor={ids.phys} className="text-[11.5px] font-medium text-ink-2">
              {T('tc.physician')}
            </label>
            <input
              id={ids.phys}
              autoFocus
              maxLength={120}
              value={physician}
              onChange={(e) => setPhysician(e.target.value)}
              placeholder="e.g. Dr. Somchai (Neurology)"
              className={field}
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label htmlFor={ids.chan} className="text-[11.5px] font-medium text-ink-2">
                {T('tc.channel')}
              </label>
              <select id={ids.chan} value={channel} onChange={(e) => setChannel(e.target.value as AcceptanceChannel)} className={field}>
                <option value="phone">Phone call</option>
                <option value="teleconsult">Tele-consult</option>
                <option value="line">LINE</option>
                <option value="moph_refer">MOPH Refer</option>
                <option value="in_person">In person</option>
                <option value="other">Other</option>
              </select>
            </div>
            <div>
              <label htmlFor={ids.hap} className="text-[11.5px] font-medium text-ink-2">
                Happened at (HH:MM)
              </label>
              <input
                id={ids.hap}
                type="text"
                inputMode="numeric"
                value={happenedClock}
                onChange={(e) => setHappenedClock(e.target.value)}
                placeholder={placeholderClock}
                className={field}
              />
            </div>
          </div>
          <p className="text-[11px] text-muted">Leave Happened at blank if decided right now ({placeholderClock}); Recorded at is stamped automatically.</p>
          <div className="flex flex-wrap gap-1.5">
            <Button size="sm" variant="primary" onClick={() => void submitAccept()} disabled={busy || physician.trim().length < 2}>
              {T('tc.confirmAccept')}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => (setForm(null), setLocalErr(null))} disabled={busy}>
              {T('common.cancel')}
            </Button>
          </div>
        </div>
      )}

      {form === 'eta' && (
        <div className="space-y-2 rounded-xl border border-black/[0.08] bg-canvas p-3" role="group" aria-label="Update transfer ETA">
          <div className="text-[12px] font-semibold text-ink">Manual ETA update</div>
          <div className="flex flex-wrap gap-1">
            {ETA_PRESETS.map((p) => (
              <button
                key={p}
                type="button"
                onClick={() => setEtaMin(p)}
                className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${etaMin === p ? 'bg-primary text-white ring-primary' : 'bg-white text-ink-2 ring-black/10 hover:bg-black/[0.04]'}`}
              >
                {p} min
              </button>
            ))}
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label htmlFor={ids.eta} className="text-[11.5px] font-medium text-ink-2">
                {T('tc.arrivingIn')}
              </label>
              <input
                id={ids.eta}
                type="number"
                min={1}
                max={720}
                value={etaMin}
                onChange={(e) => setEtaMin(Math.max(1, Math.min(720, Number(e.target.value) || 1)))}
                className={field}
              />
            </div>
            <div>
              <label htmlFor={ids.hap} className="text-[11.5px] font-medium text-ink-2">
                Happened at (HH:MM)
              </label>
              <input
                id={ids.hap}
                type="text"
                inputMode="numeric"
                value={happenedClock}
                onChange={(e) => setHappenedClock(e.target.value)}
                placeholder={placeholderClock}
                className={field}
              />
            </div>
          </div>
          <div>
            <label htmlFor={ids.etaNote} className="text-[11.5px] font-medium text-ink-2">
              Source / note (optional)
            </label>
            <input
              id={ids.etaNote}
              maxLength={200}
              value={etaNote}
              onChange={(e) => setEtaNote(e.target.value)}
              placeholder="e.g. Crew phoned from highway"
              className={field}
            />
          </div>
          <div className="flex flex-wrap gap-1.5">
            <Button size="sm" variant="primary" onClick={() => void submitEta()} disabled={busy}>
              {T('tc.saveEta')}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => (setForm(null), setLocalErr(null))} disabled={busy}>
              {T('common.cancel')}
            </Button>
          </div>
        </div>
      )}

      {form === 'cancel' && (
        <div className="space-y-2 rounded-xl border border-danger/25 bg-red-50/40 p-3" role="group" aria-label="Cancel transfer">
          <div className="text-[12px] font-semibold text-ink">Cancel / stand down transfer</div>
          <div>
            <label htmlFor={ids.cancel} className="text-[11.5px] font-medium text-ink-2">
              {T('tc.cancelReason')}
            </label>
            <input
              id={ids.cancel}
              autoFocus
              maxLength={200}
              value={cancelReason}
              onChange={(e) => setCancelReason(e.target.value)}
              placeholder="e.g. Redirected to closer hospital / patient stabilised"
              className={field}
            />
          </div>
          <div>
            <label htmlFor={ids.hap} className="text-[11.5px] font-medium text-ink-2">
              Happened at (HH:MM, optional)
            </label>
            <input
              id={ids.hap}
              type="text"
              inputMode="numeric"
              value={happenedClock}
              onChange={(e) => setHappenedClock(e.target.value)}
              placeholder={placeholderClock}
              className={field}
            />
          </div>
          <div className="flex flex-wrap gap-1.5">
            <Button size="sm" variant="danger" onClick={() => void submitCancel()} disabled={busy || cancelReason.trim().length < 3}>
              {T('tc.confirmCancel')}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => (setForm(null), setLocalErr(null))} disabled={busy}>
              {T('common.back')}
            </Button>
          </div>
        </div>
      )}

      {localErr && <p role="alert" className="rounded-lg bg-red-50 px-2.5 py-1.5 text-[11.5px] font-medium text-red-700">{localErr}</p>}
    </div>
  );
}

/** Hospital A/C coordinator (or receiving coordinator logging an inbound call): create a referral to Hospital B. */
export function NewReferralButton() {
  const be = useBackend();
  const { t: T } = useT();
  const toast = useToast();
  const ids = { hosp: useId(), proto: useId(), mob: useId(), urg: useId(), dep: useId(), hap: useId(), sum: useId() };
  const [open, setOpen] = useState(false);
  const [hospitals, setHospitals] = useState<HospitalInfo[]>([]);
  const own = be.user?.hospital ?? '';
  const lockHospital = be.user?.hospital_role === 'referring' && !!own;
  const [form, setForm] = useState<TransferCreateBody>({ referring_code: '', protocol: 'brain', contrast: false, mobility: 'stretcher', urgency: 'urgent', departure_in_min: 25, clinical_summary: '' });
  const [happenedClock, setHappenedClock] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    api.hospitals().then(
      (list) => alive && setHospitals(list.filter((h) => h.role === 'referring' && (!lockHospital || h.code === own))),
      (e: unknown) => alive && setErr(`Hospital directory unavailable: ${errText(e)}`),
    );
    return () => {
      alive = false;
    };
  }, [open, lockHospital, own]);

  if (!be.can('transfers:write')) return null;
  const referring = lockHospital ? own : form.referring_code || (hospitals.some((h) => h.code === own) ? own : (hospitals[0]?.code ?? ''));
  const set = <K extends keyof TransferCreateBody>(k: K, v: TransferCreateBody[K]) => setForm((f) => ({ ...f, [k]: v }));
  const nowMin = be.snapshot?.clock.minute;

  const submit = async () => {
    setErr(null);
    const hap = parseClockInput(happenedClock);
    if (hap !== undefined && Number.isNaN(hap)) {
      setErr('Enter happened-at time as HH:MM (e.g. 09:50), or leave blank for current clock.');
      return;
    }
    if (hap !== undefined && nowMin != null && hap > nowMin + 0.01) {
      setErr(`Happened-at time (${happenedClock}) cannot be later than current clock (${clock(nowMin)}).`);
      return;
    }
    setBusy(true);
    try {
      const summary = form.clinical_summary?.trim();
      const payload: TransferCreateBody = {
        ...form,
        referring_code: referring,
        clinical_summary: summary || undefined,
        ...(hap !== undefined ? { happened_at_minute: hap } : {}),
      };
      const res = await api.createTransfer(payload, newIdempotencyKey());
      toast.push({ tone: 'success', title: `${res.code} referral sent`, message: 'Hospital B notified — receiving staff must record physician acceptance to reserve a CT slot.' });
      setOpen(false);
      setForm((f) => ({ ...f, referring_code: '', clinical_summary: '' }));
      setHappenedClock('');
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button size="sm" variant="secondary" icon={Ambulance} onClick={() => setOpen(true)}>
        {T('tc.newReferral')}
      </Button>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="New inter-hospital referral (synthetic)"
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)} disabled={busy}>
              {T('common.cancel')}
            </Button>
            <Button variant="primary" icon={Send} onClick={() => void submit()} disabled={busy || !referring}>
              {T('tc.sendReferral')}
            </Button>
          </>
        }
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor={ids.hosp} className="text-[12px] font-medium text-ink">
              {T('tc.referring')}
            </label>
            <select id={ids.hosp} className={field} value={referring} onChange={(e) => set('referring_code', e.target.value)} data-autofocus>
              {hospitals.length === 0 && own && <option value={own}>{own}</option>}
              {hospitals.map((h) => (
                <option key={h.code} value={h.code}>
                  {h.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor={ids.proto} className="text-[12px] font-medium text-ink">
              {T('tc.protocol')}
            </label>
            <select id={ids.proto} className={field} value={form.protocol} onChange={(e) => set('protocol', e.target.value as TransferCreateBody['protocol'])}>
              <option value="brain">Brain</option>
              <option value="chest">Chest</option>
              <option value="abdomen">Abdomen / pelvis</option>
              <option value="cta">CT angiography</option>
            </select>
          </div>
          <div>
            <label htmlFor={ids.urg} className="text-[12px] font-medium text-ink">
              {T('tc.urgency')}
            </label>
            <select id={ids.urg} className={field} value={form.urgency} onChange={(e) => set('urgency', e.target.value as TransferCreateBody['urgency'])}>
              <option value="urgent">Urgent</option>
              <option value="semi_urgent">Semi-urgent</option>
            </select>
          </div>
          <div>
            <label htmlFor={ids.mob} className="text-[12px] font-medium text-ink">
              {T('tc.mobility')}
            </label>
            <select id={ids.mob} className={field} value={form.mobility} onChange={(e) => set('mobility', e.target.value as TransferCreateBody['mobility'])}>
              <option value="stretcher">Stretcher</option>
              <option value="wheelchair">Wheelchair</option>
              <option value="ambulatory">Ambulatory</option>
              <option value="icu">ICU (monitored)</option>
            </select>
          </div>
          <div>
            <label htmlFor={ids.dep} className="text-[12px] font-medium text-ink">
              {T('tc.departsIn')}
            </label>
            <input id={ids.dep} type="number" min={0} max={600} className={field} value={form.departure_in_min} onChange={(e) => set('departure_in_min', Math.max(0, Math.min(600, Number(e.target.value) || 0)))} />
          </div>
          <div>
            <label htmlFor={ids.hap} className="text-[12px] font-medium text-ink">
              Happened at (HH:MM, optional)
            </label>
            <input
              id={ids.hap}
              type="text"
              inputMode="numeric"
              className={field}
              value={happenedClock}
              onChange={(e) => setHappenedClock(e.target.value)}
              placeholder={nowMin != null ? `${clock(nowMin)} (now)` : 'HH:MM'}
            />
          </div>
          <div className="sm:col-span-2">
            <Toggle checked={form.contrast} onChange={(v) => set('contrast', v)} label="Contrast" />
          </div>
          <div className="sm:col-span-2">
            <label htmlFor={ids.sum} className="text-[12px] font-medium text-ink">
              {T('tc.summary')}
            </label>
            <input id={ids.sum} maxLength={300} className={field} value={form.clinical_summary ?? ''} onChange={(e) => set('clinical_summary', e.target.value)} placeholder="e.g. synthetic stroke work-up" />
          </div>
        </div>
        <p className="mt-2 text-[11.5px] text-muted">
          Clinical priority on the receiving CT queue is never assigned automatically — a receiving radiologist sets it if clinical urgency requires elevation.
        </p>
        {err && <p className="mt-3 rounded-xl bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">{err}</p>}
      </Modal>
    </>
  );
}
