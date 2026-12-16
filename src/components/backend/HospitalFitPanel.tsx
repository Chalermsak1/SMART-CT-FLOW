import { Building2, Clock, DoorOpen, FileSpreadsheet, Plus, Save, Trash2 } from 'lucide-react';
import { useEffect, useId, useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { CalibrationImportSummary, CalibrationReport, DepartmentSettings, HoldoutMetrics, MachineInfo, MachineSettings, NewRoom } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { Button, Card, CardHeader, Segmented } from '../layout/primitives';

const field = 'mt-1 w-full rounded-lg border border-black/10 bg-white px-2.5 py-1.5 text-[12.5px] outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:bg-canvas disabled:text-ink-2';
const label = 'text-[11.5px] font-medium text-ink';
const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');
const toClock = (min: number) => `${String(Math.floor(min / 60)).padStart(2, '0')}:${String(Math.round(min % 60)).padStart(2, '0')}`;
const fromClock = (s: string) => {
  const [h, m] = s.split(':').map(Number);
  return Number.isFinite(h) && Number.isFinite(m) ? h * 60 + m : NaN;
};

/**
 * Opening hours and emergency targets for this department (radiologist / admin). The planner counts work after
 * closing as overtime, a new day is booked from the opening hour, and the emergency board measures against the targets.
 */
export function DepartmentSettingsCard() {
  const be = useBackend();
  const toast = useToast();
  const canEdit = be.can('department:settings');
  const ids = { open: useId(), close: useId(), door: useId(), within: useId() };
  const [row, setRow] = useState<DepartmentSettings | null>(null);
  const [form, setForm] = useState({ opening: '08:00', closing: '20:00', door: '25', within: '60' });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = (s: DepartmentSettings) => {
    setRow(s);
    setForm({ opening: toClock(s.opening_min), closing: toClock(s.closing_min), door: String(s.door_to_ct_target_min), within: String(s.ct_within_target_min) });
  };
  useEffect(() => {
    let cancelled = false;
    api.departmentSettings().then((s) => !cancelled && load(s), (e) => !cancelled && setErr(errText(e)));
    return () => {
      cancelled = true;
    };
  }, []);

  const save = async () => {
    if (!row) return;
    const opening = fromClock(form.opening);
    const closing = fromClock(form.closing);
    const door = Number(form.door);
    const within = Number(form.within);
    if (!(closing > opening)) return setErr('Closing time must be after the opening time.');
    if (!(door > 0) || !(within > 0) || door > within) return setErr('Targets must be positive, and door-to-CT no longer than the CT-within target.');
    setBusy(true);
    setErr(null);
    try {
      const out = await api.updateDepartmentSettings({ opening_min: opening, closing_min: closing, door_to_ct_target_min: door, ct_within_target_min: within, expected_version: row.row_version });
      load(out);
      toast.push({ tone: 'success', title: 'Department settings saved', message: `Open ${out.opening}–${out.closing}; door-to-CT within ${out.door_to_ct_target_min} min. Re-optimise to apply the hours to today's schedule.` });
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const input = (id: string, key: keyof typeof form, text: string, type: 'time' | 'number') => (
    <div>
      <label htmlFor={id} className={label}>
        {text}
      </label>
      <input id={id} type={type} className={field} value={form[key]} disabled={!canEdit || busy || !row} min={type === 'number' ? 1 : undefined} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </div>
  );

  return (
    <Card className="p-5" aria-label="Department settings">
      <CardHeader icon={Clock} tone="primary" title="Opening hours and emergency targets" subtitle={row ? `Version ${row.row_version || 'default'} · GET/PUT /api/v1/department/settings` : 'Loading…'} />
      <div className="mt-4 grid grid-cols-2 gap-3">
        {input(ids.open, 'opening', 'Opens', 'time')}
        {input(ids.close, 'closing', 'Closes', 'time')}
        {input(ids.door, 'door', 'Door-to-CT target (min)', 'number')}
        {input(ids.within, 'within', 'CT within (min of arrival)', 'number')}
      </div>
      <p className="mt-3 text-[11.5px] text-muted">
        Work after closing counts as overtime for the planner, a new day is booked from the opening hour, and the emergency board measures today against the targets. The defaults (08:00–20:00, 25 and 60 min) are this demonstration department's; the simulated benefit study keeps them.
      </p>
      {canEdit ? (
        <div className="mt-3 flex justify-end">
          <Button size="sm" variant="primary" icon={Save} onClick={() => void save()} disabled={busy || !row}>
            Save department settings
          </Button>
        </div>
      ) : (
        <p className="mt-3 text-[11.5px] text-ink-2">Only a radiologist or an administrator can change these.</p>
      )}
      {err && (
        <p role="alert" className="mt-2 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </Card>
  );
}

const pick = (m: MachineInfo): MachineSettings => ({
  transport_from_ed_min: m.transport_from_ed_min,
  staff_ready: m.staff_ready,
  injector_prime_min: m.injector_prime_min,
  max_weight_kg: m.max_weight_kg,
  icu_capable: m.icu_capable,
});

function RoomForm({ room, canEdit, onSaved, onRemove }: { room: MachineInfo; canEdit: boolean; onSaved: (m: MachineInfo) => void; onRemove?: () => Promise<void> }) {
  const toast = useToast();
  const ids = { transport: useId(), prime: useId(), weight: useId(), staff: useId(), icu: useId(), title: useId() };
  const [form, setForm] = useState(() => pick(room));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const dirty = JSON.stringify(form) !== JSON.stringify(pick(room));

  const remove = async () => {
    if (!onRemove) return;
    setBusy(true);
    setErr(null);
    try {
      await onRemove();
    } catch (e) {
      setErr(errText(e));
      setBusy(false);
    }
  };
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const out = await api.updateMachineSettings(room.id, { ...form, expected_row_version: room.row_version });
      onSaved(out);
      toast.push({ tone: 'success', title: `${room.id} settings saved`, message: 'Emergency routing and the next re-optimisation use them; the active schedule is unchanged until then.' });
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const num = (id: string, key: 'transport_from_ed_min' | 'injector_prime_min' | 'max_weight_kg', text: string, min: number, max: number, step: number) => (
    <div>
      <label htmlFor={id} className={label}>
        {text}
      </label>
      <input id={id} type="number" className={field} min={min} max={max} step={step} value={form[key]} disabled={!canEdit || busy} onChange={(e) => setForm({ ...form, [key]: Number(e.target.value) })} />
    </div>
  );
  const box = (id: string, key: 'staff_ready' | 'icu_capable', text: string) => (
    <label htmlFor={id} className="flex items-center gap-2 text-[12px] text-ink">
      <input id={id} type="checkbox" className="h-4 w-4 accent-primary" checked={form[key]} disabled={!canEdit || busy} onChange={(e) => setForm({ ...form, [key]: e.target.checked })} />
      {text}
    </label>
  );

  return (
    <div role="group" aria-labelledby={ids.title} className="rounded-xl bg-canvas p-3">
      <div className="flex items-baseline justify-between gap-2">
        <h3 id={ids.title} className="text-[13px] font-semibold text-ink">
          {room.id}
        </h3>
        <span className="truncate text-[11px] text-muted">{room.name}</span>
      </div>
      <div className="mt-2 grid grid-cols-3 gap-2">
        {num(ids.transport, 'transport_from_ed_min', 'ED to room (min)', 0, 30, 0.5)}
        {num(ids.prime, 'injector_prime_min', 'Injector priming (min)', 0, 10, 0.5)}
        {num(ids.weight, 'max_weight_kg', 'Weight limit (kg)', 80, 350, 5)}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1">
        {box(ids.staff, 'staff_ready', 'CT staff on site')}
        {box(ids.icu, 'icu_capable', 'ICU patients')}
        {onRemove && (
          <Button size="sm" variant="ghost" icon={Trash2} className={canEdit ? '' : 'ml-auto'} onClick={() => void remove()} disabled={busy}>
            Remove {room.id}
          </Button>
        )}
        {canEdit && (
          <Button size="sm" variant="secondary" icon={Save} className="ml-auto" onClick={() => void save()} disabled={busy || !dirty}>
            Save {room.id}
          </Button>
        )}
      </div>
      {err && (
        <p role="alert" className="mt-1.5 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </div>
  );
}

/** Each room's local facts (radiographer / admin). Emergency routing reads them from the next analysis on. */
const LANES = [
  { value: 'fast_track' as const, label: 'Fast-track (like CT-1)' },
  { value: 'complex' as const, label: 'Complex (like CT-2)' },
];

/** A new CT room (department managers): it works like its lane's reference room and joins the plan at the next
 * approved re-optimisation. */
function AddRoomForm({ onAdded }: { onAdded: (m: MachineInfo) => void }) {
  const be = useBackend();
  const toast = useToast();
  const ids = { title: useId(), id: useId(), name: useId(), ae: useId() };
  const [form, setForm] = useState<NewRoom>({ id: '', name: '', lane: 'complex', ae_title: '' });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const add = async () => {
    setBusy(true);
    setErr(null);
    try {
      const body = { ...form, id: form.id.trim().toUpperCase(), name: form.name.trim(), ae_title: form.ae_title.trim().toUpperCase() };
      const out = await api.addRoom(body);
      onAdded(out);
      setForm({ id: '', name: '', lane: form.lane, ae_title: '' });
      toast.push({ tone: 'success', title: `${out.id} added`, message: 'It joins the plan when a re-optimisation that uses it is approved; until then only idle-room assist sends patients there.' });
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const text = (id: string, key: 'id' | 'name' | 'ae_title', title: string, placeholder: string, max: number) => (
    <div>
      <label htmlFor={id} className={label}>
        {title}
      </label>
      <input id={id} className={field} value={form[key]} maxLength={max} placeholder={placeholder} disabled={busy} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
    </div>
  );
  return (
    <div role="group" aria-labelledby={ids.title} className="rounded-xl border border-dashed border-black/15 p-3">
      <h3 id={ids.title} className="text-[13px] font-semibold text-ink">
        Add a CT room
      </h3>
      <div className="mt-2 grid grid-cols-3 gap-2">
        {text(ids.id, 'id', 'Room id', 'CT-3', 8)}
        {text(ids.name, 'name', 'Name', 'CT-3 Complex (64-slice)', 80)}
        {text(ids.ae, 'ae_title', 'Scanner AE title (DICOM)', 'CT3', 16)}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <Segmented size="sm" label="Works like" value={form.lane} onChange={(v) => setForm({ ...form, lane: v })} options={LANES} />
        <Button size="sm" variant="secondary" icon={Plus} className="ml-auto" onClick={() => void add()} disabled={busy || !form.id.trim() || !form.name.trim() || !form.ae_title.trim()}>
          Add room
        </Button>
      </div>
      {err && (
        <p role="alert" className="mt-1.5 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </div>
  );
}

export function RoomSettingsCard() {
  const be = useBackend();
  const canEdit = be.can('machines:write');
  const canChangeRooms = be.can('department:settings');
  const [rooms, setRooms] = useState<MachineInfo[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    api.machines().then((m) => !cancelled && setRooms(m), (e) => !cancelled && setErr(errText(e)));
    return () => {
      cancelled = true;
    };
  }, []);
  return (
    <Card className="p-5" aria-label="Room settings">
      <CardHeader icon={DoorOpen} tone="teal" title="Rooms" subtitle="Walking time from the ED, staff on site or on call, injector, table limit · PUT /api/v1/machines/{id}/settings" />
      <div className="mt-4 space-y-2">
        {rooms?.map((r) => (
          <RoomForm
            key={`${r.id}:${r.row_version}`}
            room={r}
            canEdit={canEdit}
            onSaved={(m) => setRooms((rs) => rs?.map((x) => (x.id === m.id ? m : x)) ?? null)}
            onRemove={
              canChangeRooms && r.reference === false
                ? async () => {
                    await api.removeRoom(r.id);
                    setRooms((rs) => rs?.filter((x) => x.id !== r.id) ?? null);
                    await be.refresh();
                  }
                : undefined
            }
          />
        ))}
        {!rooms && !err && <p className="text-[12px] text-muted">Loading…</p>}
        {rooms && canChangeRooms && <AddRoomForm onAdded={(m) => setRooms((rs) => [...(rs ?? []), m].sort((a, b) => a.id.localeCompare(b.id)))} />}
      </div>
      <p className="mt-3 text-[11.5px] text-muted">
        When CT staff are not on site, an emergency's routing adds the time to call them in, which a pre-alert overlaps with the patient's journey. An added room takes the capabilities and speed of its lane's reference room; a room with history cannot be removed, only taken out of service. The benefit study and the offline demo keep the two reference rooms.
      </p>
      {!canEdit && <p className="mt-1 text-[11.5px] text-ink-2">Only a radiographer or an administrator can change these.</p>}
      {err && (
        <p role="alert" className="mt-2 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </Card>
  );
}

const pct = (v: number) => `${Math.round(v * 100)}%`;
const SKIP_LABEL: Record<string, string> = { date: 'unreadable date', protocol: 'unknown protocol', contrast: 'contrast not yes/no', room_minutes: 'room time missing or outside 2–180 min' };

function HoldoutTable({ cur, imp }: { cur: HoldoutMetrics; imp: HoldoutMetrics }) {
  const row = (name: string, a: string, b: string) => (
    <tr className="border-t border-black/[0.06]">
      <th scope="row" className="py-1 pr-3 text-left font-medium text-ink-2">
        {name}
      </th>
      <td className="num py-1 pr-3 text-right">{a}</td>
      <td className="num py-1 text-right font-semibold text-ink">{b}</td>
    </tr>
  );
  return (
    <table className="mt-3 w-full text-[12px]" aria-label="Check on the later 30% of the data">
      <thead>
        <tr className="text-[11px] text-muted">
          <th scope="col" className="pb-1 text-left font-medium">
            {cur.n} later rows the fit did not see
          </th>
          <th scope="col" className="pb-1 pr-3 text-right font-medium">
            Today's model
          </th>
          <th scope="col" className="pb-1 text-right font-medium">
            With your data
          </th>
        </tr>
      </thead>
      <tbody>
        {row('Typical error (min)', cur.mae_min.toFixed(2), imp.mae_min.toFixed(2))}
        {row('Bias (min, + = longer than predicted)', cur.bias_min.toFixed(2), imp.bias_min.toFixed(2))}
        {row('Within P80 (target 80%)', pct(cur.p80_coverage), pct(imp.p80_coverage))}
        {row('Within P90 (target 90%)', pct(cur.p90_coverage), pct(imp.p90_coverage))}
      </tbody>
    </table>
  );
}

/**
 * Tune the room-time predictions with the department's own past room times: a CSV export without identifiers is
 * fitted on its earlier 70% and checked on the later 30%. Applying it (ai:train) makes it the starting point that
 * live recalibration refines; nothing changes before that.
 */
export function CalibrationImportCard() {
  const be = useBackend();
  const toast = useToast();
  const canCheck = be.can('analytics:run') || be.can('ai:train');
  const canApply = be.can('ai:train');
  const ids = { file: useId(), note: useId() };
  const [csv, setCsv] = useState<string | null>(null);
  const [rep, setRep] = useState<CalibrationReport | null>(null);
  const [inUse, setInUse] = useState<CalibrationImportSummary | null>(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.calibrationImport().then((s) => !cancelled && setInUse(s), () => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const check = async (text: string) => {
    setCsv(text);
    setRep(null);
    setBusy(true);
    setErr(null);
    try {
      setRep(await api.previewCalibrationImport(text));
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const example = async () => {
    setBusy(true);
    setErr(null);
    try {
      const text = await api.calibrationSample();
      setNote('synthetic example (made-up department)');
      await check(text);
    } catch (e) {
      setErr(errText(e));
      setBusy(false);
    }
  };
  const onFile = async (f: File | undefined) => {
    if (!f) return;
    if (f.size > 2_000_000) return setErr('The file is larger than 2 MB; split it by month.');
    await check(await f.text());
  };
  const apply = async () => {
    if (!csv) return;
    setBusy(true);
    setErr(null);
    try {
      const out = await api.applyCalibrationImport(csv, note.trim());
      toast.push({ tone: 'success', title: 'Predictions now start from your data', message: `${out.version}: ${out.rows.used} room times. Live sessions keep refining it.` });
      setRep(null);
      setCsv(null);
      setInUse(await api.calibrationImport());
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.removeCalibrationImport();
      setInUse(null);
      toast.push({ tone: 'success', title: 'Import no longer used', message: 'Predictions are calibrated from live sessions only.' });
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const skipped = rep ? Object.entries(rep.rows.skipped) : [];

  return (
    <Card className="p-5" aria-label="Tune predictions with your own room times">
      <CardHeader icon={FileSpreadsheet} tone="teal" title="Tune predictions with your own room times" subtitle="CSV export of past CT room times, no identifiers · POST /api/v1/ai/calibration-import/preview" />
      {inUse && (
        <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl bg-teal/[0.07] px-3 py-2 text-[12px] text-ink">
          <span>
            In use: {inUse.version} · {inUse.rows} rows{inUse.date_range ? `, ${inUse.date_range[0]} to ${inUse.date_range[1]}` : ''}
            {inUse.note ? ` · ${inUse.note}` : ''}
          </span>
          {canApply && (
            <Button size="sm" variant="ghost" className="ml-auto" onClick={() => void remove()} disabled={busy}>
              Stop using it
            </Button>
          )}
        </div>
      )}
      {inUse && !inUse.active_model_tuned && (
        <p role="status" className="mt-2 rounded-xl bg-amber-50 px-3 py-2 text-[12px] text-amber-900">
          The model in use now is not tuned by this import (it was activated after the import was checked); the baseline still is. To tune it, check the file again and apply.
        </p>
      )}
      <p className="mt-3 text-[11.5px] text-ink-2">
        Columns: <code className="font-mono text-[11px]">date, protocol, contrast, room_minutes</code> (optional: time, machine, category, mobility, weight_kg). Room minutes run from room-in to room-out. Files with HN, names, ID numbers, phone, address, birth date or accession numbers are refused; only totals are kept, never the rows.
      </p>
      {canCheck ? (
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor={ids.file} className={label}>
              CSV file of past room times
            </label>
            <input id={ids.file} type="file" accept=".csv,text/csv" className="mt-1 block text-[12px] file:mr-2 file:rounded-lg file:border-0 file:bg-canvas file:px-2.5 file:py-1.5 file:text-[12px] file:font-semibold" disabled={busy} onChange={(e) => void onFile(e.target.files?.[0])} />
          </div>
          <Button size="sm" variant="secondary" onClick={() => void example()} disabled={busy}>
            Use the synthetic example
          </Button>
        </div>
      ) : (
        <p className="mt-3 text-[11.5px] text-ink-2">Checking an import needs the analytics or model-training permission.</p>
      )}
      {busy && <p className="mt-2 text-[12px] text-muted">Checking…</p>}
      {rep && (
        <div className="mt-3 rounded-xl bg-canvas p-3">
          <p className="text-[12px] text-ink">
            {rep.rows.used} of {rep.rows.read} rows used ({rep.split.first} to {rep.split.last}); fitted on {rep.split.fit} up to {rep.split.fit_until}, checked on the {rep.split.holdout} after.
            {skipped.length > 0 && ` Skipped: ${skipped.map(([k, v]) => `${v} ${SKIP_LABEL[k] ?? k}`).join(', ')}.`}
            {rep.ignored_columns.length > 0 && ` Ignored columns: ${rep.ignored_columns.join(', ')}.`}
          </p>
          <p className="mt-1 text-[11.5px] text-ink-2">
            {rep.model.kind === 'trained'
              ? `Checked against the trained model in use (${rep.model.label ?? `version ${rep.model.version_id}`}); applying adjusts it, and the baseline is tuned too.`
              : 'Checked against the baseline model in use.'}
          </p>
          <HoldoutTable cur={rep.holdout.current} imp={rep.holdout.imported} />
          <p className="mt-2 text-[11.5px] text-ink-2">
            Per protocol: {Object.entries(rep.factors).map(([k, v]) => `${k} ×${v.toFixed(2)}`).join(', ') || 'too few rows per protocol to adjust'}.
          </p>
          <p className={`mt-2 text-[12px] font-medium ${rep.better_on_holdout ? 'text-success' : 'text-amber-800'}`}>
            {rep.better_on_holdout
              ? 'On the later data, predictions with your data are closer and the P90 range holds its target (within sampling error).'
              : 'On the later data this does not clearly improve the predictions; applying it is not recommended.'}
          </p>
          {canApply && (
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <div className="min-w-[220px] flex-1">
                <label htmlFor={ids.note} className={label}>
                  Where the data came from (optional)
                </label>
                <input id={ids.note} className={field} value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} placeholder="e.g. RIS export, Oct–Nov" />
              </div>
              <Button size="sm" variant="primary" onClick={() => void apply()} disabled={busy}>
                Apply to predictions
              </Button>
            </div>
          )}
        </div>
      )}
      <p className="mt-3 text-[11.5px] text-muted">
        Applying it tunes the baseline, and the trained model if one is in use; live sessions then refine the baseline (a trained model keeps the imported adjustment until it is removed). In this demo the simulated patients do not follow your data, so live recalibration pulls the baseline back over the day.
      </p>
      {err && (
        <p role="alert" className="mt-2 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </Card>
  );
}

/** "Fit to your hospital": the settings a department adjusts to its own practice. */
export function HospitalFitPanel() {
  return (
    <div className="space-y-5">
      <div className="flex items-center gap-2">
        <Building2 className="h-4 w-4 text-primary" aria-hidden />
        <h2 className="text-[17px] font-semibold tracking-[-0.015em] text-ink">Fit to your hospital</h2>
        <span className="text-[12px] text-muted">Hours, targets and rooms as your department runs them — every change is versioned and audited</span>
      </div>
      <div className="grid gap-5 xl:grid-cols-12">
        <div className="xl:col-span-5">
          <DepartmentSettingsCard />
        </div>
        <div className="xl:col-span-7">
          <RoomSettingsCard />
        </div>
        <div className="xl:col-span-12">
          <CalibrationImportCard />
        </div>
      </div>
    </div>
  );
}
