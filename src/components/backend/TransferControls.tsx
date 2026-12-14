import { Ambulance, Navigation, Send, TrafficCone, UserCheck } from 'lucide-react';
import { useEffect, useId, useState } from 'react';
import { ApiError, api, newIdempotencyKey } from '../../api/client';
import type { HospitalInfo, TransferCreateBody, TransferSnapshot } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { Button, Modal, Toggle } from '../layout/primitives';

const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');

type Action = 'accept' | 'ready' | 'depart' | 'traffic';

const DONE: Record<Action, { tone: 'success' | 'info' | 'warning'; title: (code: string) => string; message: string }> = {
  accept: { tone: 'success', title: (c) => `${c} accepted`, message: 'Pre-registered and slotted — referring hospital notified.' },
  ready: { tone: 'info', title: (c) => `${c}: patient ready`, message: 'Referring hospital reports the patient ready for transport.' },
  depart: { tone: 'info', title: (c) => `${c}: ambulance departed`, message: 'Simulated GPS tracking started; ETA and CT-ready time update live.' },
  traffic: { tone: 'warning', title: (c) => `${c}: +10 min traffic delay reported`, message: 'ETA, CT-ready time and buffer recalculated; staff notified.' },
};

/** Status-appropriate workflow buttons for one transfer (Hospital A and B coordinators). */
export function TransferActions({ tr }: { tr: TransferSnapshot }) {
  const be = useBackend();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  if (!be.can('transfers:write')) return null;

  const act = async (what: Action) => {
    setBusy(true);
    try {
      if (what === 'accept') await api.acceptTransfer(tr.id);
      else if (what === 'ready') await api.transferPatientReady(tr.id);
      else if (what === 'depart') await api.departTransfer(tr.id);
      else await api.reportTraffic(tr.id, 10);
      const d = DONE[what];
      toast.push({ tone: d.tone, title: d.title(tr.code), message: d.message });
      await be.refresh();
    } catch (e) {
      toast.push({ tone: 'warning', title: 'Transfer action failed', message: errText(e) });
    } finally {
      setBusy(false);
    }
  };

  const s = tr.status;
  return (
    <div className="flex flex-wrap gap-1.5">
      {s === 'requested' && (
        <Button size="sm" variant="primary" onClick={() => void act('accept')} disabled={busy}>
          Accept transfer
        </Button>
      )}
      {s === 'accepted' && (
        <Button size="sm" variant="secondary" icon={UserCheck} onClick={() => void act('ready')} disabled={busy}>
          Patient ready
        </Button>
      )}
      {(s === 'accepted' || s === 'patient_ready') && (
        <Button size="sm" variant="primary" icon={Navigation} onClick={() => void act('depart')} disabled={busy}>
          Ambulance departed
        </Button>
      )}
      {(s === 'departed' || s === 'patient_ready' || s === 'accepted') && (
        <Button size="sm" variant="secondary" icon={TrafficCone} onClick={() => void act('traffic')} disabled={busy}>
          Report +10 min delay
        </Button>
      )}
    </div>
  );
}

const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[13px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40';

/** Hospital A/C coordinator: send a new (synthetic) referral to Hospital B. */
export function NewReferralButton() {
  const be = useBackend();
  const toast = useToast();
  const ids = { hosp: useId(), proto: useId(), mob: useId(), urg: useId(), dep: useId(), sum: useId() };
  const [open, setOpen] = useState(false);
  const [hospitals, setHospitals] = useState<HospitalInfo[]>([]);
  const own = be.user?.hospital ?? '';
  const [form, setForm] = useState<TransferCreateBody>({ referring_code: '', protocol: 'brain', contrast: false, mobility: 'stretcher', urgency: 'urgent', departure_in_min: 25, clinical_summary: '' });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    api.hospitals().then(
      (list) => alive && setHospitals(list.filter((h) => h.role === 'referring')),
      (e: unknown) => alive && setErr(`Hospital directory unavailable: ${errText(e)}`),
    );
    return () => {
      alive = false;
    };
  }, [open]);

  if (!be.can('transfers:write')) return null;
  const referring = form.referring_code || (hospitals.some((h) => h.code === own) ? own : (hospitals[0]?.code ?? ''));
  const set = <K extends keyof TransferCreateBody>(k: K, v: TransferCreateBody[K]) => setForm((f) => ({ ...f, [k]: v }));

  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      const summary = form.clinical_summary?.trim();
      const res = await api.createTransfer({ ...form, referring_code: referring, clinical_summary: summary || undefined }, newIdempotencyKey());
      toast.push({ tone: 'success', title: `${res.code} referral sent`, message: 'Hospital B notified via the FHIR mock (ServiceRequest + Task) — accept it to reserve a CT slot.' });
      setOpen(false);
      setForm((f) => ({ ...f, referring_code: '', clinical_summary: '' }));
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
        New referral
      </Button>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="New inter-hospital referral (synthetic)"
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)} disabled={busy}>
              Cancel
            </Button>
            <Button variant="primary" icon={Send} onClick={() => void submit()} disabled={busy || !referring}>
              Send referral
            </Button>
          </>
        }
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor={ids.hosp} className="text-[12px] font-medium text-ink">
              Referring hospital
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
              Protocol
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
              Urgency
            </label>
            <select id={ids.urg} className={field} value={form.urgency} onChange={(e) => set('urgency', e.target.value as TransferCreateBody['urgency'])}>
              <option value="urgent">Urgent</option>
              <option value="semi_urgent">Semi-urgent</option>
            </select>
          </div>
          <div>
            <label htmlFor={ids.mob} className="text-[12px] font-medium text-ink">
              Mobility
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
              Departs in (min)
            </label>
            <input id={ids.dep} type="number" min={0} max={600} className={field} value={form.departure_in_min} onChange={(e) => set('departure_in_min', Math.max(0, Math.min(600, Number(e.target.value) || 0)))} />
          </div>
          <div className="self-end pb-1">
            <Toggle checked={form.contrast} onChange={(v) => set('contrast', v)} label="Contrast" />
          </div>
          <div className="sm:col-span-2">
            <label htmlFor={ids.sum} className="text-[12px] font-medium text-ink">
              Clinical summary (synthetic, no real patient data)
            </label>
            <input id={ids.sum} maxLength={300} className={field} value={form.clinical_summary ?? ''} onChange={(e) => set('clinical_summary', e.target.value)} placeholder="e.g. synthetic stroke work-up" />
          </div>
        </div>
        {err && <p className="mt-3 rounded-xl bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">{err}</p>}
      </Modal>
    </>
  );
}
