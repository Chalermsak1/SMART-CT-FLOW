import { CircleAlert, RadioTower, Undo2 } from 'lucide-react';
import { useState } from 'react';
import { ApiError, api } from '../../api/client';
import type { DicomGatewayInfo, MachineSnapshot } from '../../api/types';
import { useBackend } from '../../hooks/useBackend';
import { useToast } from '../../hooks/useToast';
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
