import { CircleAlert, DoorOpen, RadioTower, Undo2 } from 'lucide-react';
import { useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { DicomGatewayInfo, MachineSnapshot } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
import { clock } from '../../lib/format';
import { Badge, Button } from '../layout/primitives';

type Room = Pick<MachineSnapshot, 'id' | 'scanner'>;
const errText = (e: unknown) => (e instanceof ApiError ? e.message : 'Unexpected error');

/** Header badges: who drives the room, an unscheduled scan the scanner reported, and an offline gateway. */
export function ScannerBadges({ m, dicom }: { m: Room; dicom?: DicomGatewayInfo }) {
  const sc = m.scanner;
  if (!sc || sc.progress_source !== 'modality') return null;
  return (
    <>
      <Badge tone="primary" icon={RadioTower} title={`Room in, scan start and scan end come from ${sc.ae_title}'s DICOM reports (MPPS); its console reads the approved schedule (Modality Worklist)`}>
        Scanner-driven · {sc.ae_title}
      </Badge>
      {sc.overdue_min != null && (
        <Badge tone="warning" icon={CircleAlert} title="The scanner has not reported the end of the procedure long after it was expected">
          Scanner overdue
        </Badge>
      )}
      {sc.unscheduled_in_progress && (
        <Badge tone="warning" icon={CircleAlert} title="The scanner reports a procedure that matches no order. The room counts as busy until the scanner reports it ended.">
          Unscheduled scan
        </Badge>
      )}
      {dicom && !dicom.listening && (
        <Badge tone="danger" icon={CircleAlert} title="The scanner cannot report while the gateway is off">
          DICOM gateway offline
        </Badge>
      )}
    </>
  );
}

/**
 * Radiographer / admin: hand a room to its CT scanner (DICOM worklist + MPPS) or back to the simulation. The server
 * refuses a hand-over while the gateway is off, and a hand-back while the scanner has a procedure in progress.
 */
export function ScannerSourceControl({ m, dicom }: { m: Room; dicom?: DicomGatewayInfo }) {
  const be = useBackend();
  const toast = useToast();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const sc = m.scanner;
  if (!sc || !be.can('machines:write')) return null;
  const scannerDriven = sc.progress_source === 'modality';
  if (!scannerDriven && !dicom?.listening) return null;

  const send = async (source: 'simulation' | 'modality') => {
    setBusy(true);
    setErr(null);
    try {
      await api.setProgressSource(m.id, source);
      toast.push(
        source === 'modality'
          ? { tone: 'success', title: `${m.id} now follows its scanner`, message: `${sc.ae_title} reads its worklist from the approved schedule; its scan reports move the room.` }
          : { tone: 'success', title: `${m.id} back on the simulation`, message: 'The simulation calls and scans the next patient again.' },
      );
      setConfirming(false);
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2">
      {scannerDriven ? (
        <Button size="sm" variant="ghost" icon={Undo2} onClick={() => void send('simulation')} disabled={busy}>
          Return {m.id} to the simulation
        </Button>
      ) : !confirming ? (
        <Button size="sm" variant="ghost" icon={RadioTower} onClick={() => setConfirming(true)}>
          Drive {m.id} from its scanner
        </Button>
      ) : (
        <div className="rounded-xl bg-canvas p-3">
          <p className="text-[12px] text-ink-2">
            The simulation stops starting patients in {m.id}; only {sc.ae_title}'s DICOM reports (MPPS) do. Its console's worklist shows the approved schedule. A patient already in the room finishes first.
          </p>
          <div className="mt-2 flex justify-end gap-1.5">
            <Button size="sm" variant="ghost" onClick={() => setConfirming(false)} disabled={busy}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" onClick={() => void send('modality')} disabled={busy}>
              Hand {m.id} to its scanner
            </Button>
          </div>
        </div>
      )}
      {err && (
        <p role="alert" className="mt-1.5 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </div>
  );
}

/**
 * Room free: the scanner started a procedure and never reported its end (lost MPPS COMPLETED, an unscheduled
 * procedure). Everyone sees the overdue warning; radiographers and admins can release the room, recording whether
 * the patient was scanned. The room time is then not measured, so it does not feed the predictions.
 */
export function RoomFreeControl({ m }: { m: Room }) {
  const be = useBackend();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const sc = m.scanner;
  const rel = sc?.progress_source === 'modality' ? sc.release : null;
  if (!sc || !rel) return null;
  const canRelease = be.can('machines:write');
  const what = rel.kind === 'session' ? `${rel.pseudo_id}'s scan` : 'an unscheduled procedure';

  const send = async (outcome: 'scanned' | 'not_scanned') => {
    setBusy(true);
    setErr(null);
    try {
      const out = await api.releaseRoom(m.id, rel.exam_id, outcome);
      toast.push({ tone: 'success', title: `${m.id} is free`, message: `${out.released}. The room time is not measured, so it does not feed the predictions.` });
      setOpen(false);
      await be.refresh();
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2">
      {sc.overdue_min != null && (
        <p role="status" className="rounded-xl bg-amber-50 px-3 py-2 text-[12px] text-amber-900">
          {sc.ae_title} has not reported the end of {what} (started {clock(rel.since)}, {Math.round(sc.overdue_min)} min past the expected end). The room stays busy in the plan until it does{canRelease ? ', or until you release it' : ''}.
        </p>
      )}
      {canRelease && !open && (
        <Button size="sm" variant="ghost" icon={DoorOpen} className="mt-1" onClick={() => setOpen(true)} ariaLabel={`Room free on ${m.id}`}>
          Room free
        </Button>
      )}
      {canRelease && open && (
        <div className="mt-1 rounded-xl bg-canvas p-3">
          <p className="text-[12px] text-ink-2">
            Release {m.id} although {sc.ae_title} has not reported the end of {what}. The scanner's report is kept as it is; a late report changes nothing.
          </p>
          <div className="mt-2 flex flex-wrap justify-end gap-1.5">
            <Button size="sm" variant="ghost" onClick={() => setOpen(false)} disabled={busy}>
              Cancel
            </Button>
            {rel.kind === 'session' ? (
              <>
                <Button size="sm" variant="secondary" onClick={() => void send('not_scanned')} disabled={busy}>
                  Left unscanned — back to the queue
                </Button>
                <Button size="sm" variant="primary" onClick={() => void send('scanned')} disabled={busy}>
                  Scan done — room free
                </Button>
              </>
            ) : (
              <Button size="sm" variant="primary" onClick={() => void send('scanned')} disabled={busy}>
                Procedure ended — room free
              </Button>
            )}
          </div>
        </div>
      )}
      {err && (
        <p role="alert" className="mt-1.5 text-[12px] font-medium text-red-700">
          {err}
        </p>
      )}
    </div>
  );
}
