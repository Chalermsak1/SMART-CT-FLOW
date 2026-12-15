"""DICOM gateway (pynetdicom): Verification, Modality Worklist C-FIND and MPPS N-CREATE / N-SET as an SCP.

Runs in the API process (one process only: it binds a TCP port), serialised with the live engine through the same
operations lock as the REST API. Every DICOM exchange is logged as an IntegrationMessage with patient identity
removed: the system holds pseudonyms only, but a scanner console could add a typed-in name.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

from pydicom.dataset import Dataset
from pydicom.uid import generate_uid
from pynetdicom import AE, evt
from pynetdicom.sop_class import ModalityPerformedProcedureStep, ModalityWorklistInformationFind, Verification

from app.integrations.dicom import mpps as P

log = logging.getLogger("smartct.dicom")

# Patient identity attributes (PS3.15 E.1-1 basic profile subset) dropped from logged payloads.
IDENTITY_TAGS = {"00100010", "00100030", "00100032", "00101000", "00101001", "00101040", "00101060", "00102154",
                 "00102160", "00101005", "00100050", "00101002", "00102150", "00102152"}


def redact(doc: Any) -> Any:
    """DICOM JSON with patient identity removed (recursively, including sequences)."""
    if isinstance(doc, dict):
        return {k: redact(v) for k, v in doc.items() if k not in IDENTITY_TAGS}
    if isinstance(doc, list):
        return [redact(v) for v in doc]
    return doc


def _json(ds: Dataset | None) -> dict:
    if ds is None:
        return {}
    try:
        return redact(ds.to_json_dict())
    except Exception:  # noqa: BLE001 - logging must never break the exchange
        return {"note": "dataset could not be serialised"}


def _failure(status: int, comment: str) -> Dataset:
    ds = Dataset()
    ds.Status = status
    ds.ErrorComment = comment[:64]
    if comment.startswith("A710"):
        ds.ErrorID = 0xA710
    return ds


class DicomGateway:
    def __init__(self, *, ae_title: str, host: str, port: int, allowed_calling_aets: set[str] | None = None) -> None:
        self.ae_title, self.host, self.port = ae_title, host, port
        self.allowed = {a.strip() for a in (allowed_calling_aets or set()) if a.strip()}
        self._server = None
        self.last_error: str | None = None

    @property
    def running(self) -> bool:
        return self._server is not None

    def start(self) -> None:
        ae = AE(ae_title=self.ae_title)
        for ctx in (Verification, ModalityWorklistInformationFind, ModalityPerformedProcedureStep):
            ae.add_supported_context(ctx)
        if self.allowed:
            ae.require_calling_aet = sorted(self.allowed)
        handlers = [(evt.EVT_C_ECHO, self._echo), (evt.EVT_C_FIND, self._find),
                    (evt.EVT_N_CREATE, self._n_create), (evt.EVT_N_SET, self._n_set)]
        try:
            self._server = ae.start_server((self.host, self.port), block=False, evt_handlers=handlers)
        except OSError as exc:
            self.last_error = f"cannot listen on {self.host}:{self.port}: {exc}"
            log.error("DICOM gateway: %s", self.last_error)
            return
        log.info("DICOM gateway %s listening on %s:%s", self.ae_title, self.host, self.port)

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server = None

    # --- handlers ---------------------------------------------------------------------------------------------
    @staticmethod
    def _db():  # noqa: ANN205
        from app.database.session import SessionLocal

        return SessionLocal()

    @staticmethod
    def _log(db, kind: str, calling: str, logical_id: str | None, payload: dict, valid: bool,  # noqa: ANN001
             errors: list | None = None) -> None:
        from app.models import IntegrationMessage

        db.add(IntegrationMessage(direction="inbound", resource_type=kind, logical_id=(logical_id or "")[:64] or None,
                                  payload={"calling_ae": calling, **payload}, valid=valid, errors=errors or []))

    def _echo(self, event) -> int:  # noqa: ANN001
        return 0x0000

    def _find(self, event) -> Iterator[tuple[int, Dataset | None]]:  # noqa: ANN001
        from app.services import modality as M
        from app.services.clock import sim_now
        from app.simulation.engine import OPS_LOCK

        calling = event.assoc.requestor.ae_title
        if event.request.AffectedSOPClassUID != ModalityWorklistInformationFind:
            yield 0xA900, None  # identifier does not match SOP class
            return
        query = event.identifier
        with OPS_LOCK, self._db() as db:
            results = M.worklist(db, sim_now(db), query)
            self._log(db, "DICOM MWL C-FIND", calling, None, {"query": _json(query), "matches": len(results)}, True)
            db.commit()
        for item in results:
            if event.is_cancelled:
                yield 0xFE00, None
                return
            yield 0xFF00, item

    def _apply(self, kind: str, calling: str, uid: str, payload: dict, action) -> Dataset | None:  # noqa: ANN001
        """Run one MPPS change under the operations lock and log it. Returns a failure status dataset, or None."""
        from app.simulation.engine import OPS_LOCK

        with OPS_LOCK, self._db() as db:
            try:
                action(db)
                self._log(db, kind, calling, uid, payload, True)
                db.commit()
                return None
            except Exception as exc:  # noqa: BLE001 - the scanner always gets a DIMSE status back
                db.rollback()
                if isinstance(exc, P.MppsError):
                    status, comment = exc.status, exc.comment
                else:
                    log.exception("DICOM %s from %s failed", kind, calling)
                    status, comment = P.PROCESSING_FAILURE, "processing failure (see server log)"
                self._log(db, kind, calling, uid, payload, False, [{"status": f"0x{status:04X}", "comment": comment}])
                db.commit()
                return _failure(status, comment)

    def _n_create(self, event) -> tuple[int | Dataset, Dataset | None]:  # noqa: ANN001
        from app.services import modality as M
        from app.services.clock import sim_now

        req, calling = event.request, event.assoc.requestor.ae_title
        if req.AffectedSOPClassUID != ModalityPerformedProcedureStep:
            return 0x0122, None  # SOP class not supported
        uid, attrs = str(req.AffectedSOPInstanceUID or generate_uid()), event.attribute_list
        failed = self._apply("DICOM MPPS N-CREATE", calling, uid, {"attributes": _json(attrs)},
                             lambda db: M.mpps_create(db, attrs, uid, calling_ae=calling, now=sim_now(db)))
        if failed is not None:
            return failed, None
        if req.AffectedSOPInstanceUID is None:
            attrs.AffectedSOPInstanceUID = uid
        return 0x0000, attrs

    def _n_set(self, event) -> tuple[int | Dataset, Dataset | None]:  # noqa: ANN001
        from app.services import modality as M
        from app.services.clock import sim_now

        req, calling = event.request, event.assoc.requestor.ae_title
        if req.RequestedSOPClassUID != ModalityPerformedProcedureStep:
            return 0x0122, None
        uid, mods = str(req.RequestedSOPInstanceUID), event.modification_list
        failed = self._apply("DICOM MPPS N-SET", calling, uid, {"modifications": _json(mods)},
                             lambda db: M.mpps_set(db, uid, mods, now=sim_now(db)))
        return (failed, None) if failed is not None else (0x0000, mods)

gateway: DicomGateway | None = None  # the process-wide gateway, when SMARTCT_DICOM_ENABLED=true


def listening() -> bool:
    return gateway is not None and gateway.running


def summary() -> dict:
    from app.core.config import get_settings

    s = get_settings()
    return {"listening": listening(), "ae_title": gateway.ae_title if gateway else s.dicom_ae_title,
            "port": gateway.port if gateway else s.dicom_port}


def start_from_settings() -> DicomGateway | None:
    from app.core.config import get_settings

    global gateway
    s = get_settings()
    if not s.dicom_enabled:
        return None
    gateway = DicomGateway(ae_title=s.dicom_ae_title, host=s.dicom_host, port=s.dicom_port,
                           allowed_calling_aets=s.dicom_allowed_aet_set)
    gateway.start()
    return gateway


def stop() -> None:
    global gateway
    if gateway is not None:
        gateway.stop()
        gateway = None
