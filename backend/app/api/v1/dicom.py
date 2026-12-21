"""CT scanner integration (DICOM): gateway status, what each console's worklist shows, and recent MPPS reports."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require, require_department_staff
from app.core.config import get_settings
from app.core.permissions import Perm
from app.database.session import get_db
from app.integrations.dicom import server
from app.models import CTMachine, IntegrationMessage, PerformedProcedureStep, ScanSession, User
from app.services import modality as M
from app.services.clock import sim_now

router = APIRouter(prefix="/dicom", tags=["dicom"])


def _step(p: PerformedProcedureStep, now) -> dict:  # noqa: ANN001
    return {"sop_instance_uid": p.sop_instance_uid, "status": p.status, "machine_id": p.machine_id,
            "station_ae": p.station_ae, "calling_ae": p.calling_ae, "accession": p.accession, "exam_id": p.exam_id,
            "unscheduled": p.unscheduled, "started_min": now.minutes(p.started_at), "ended_min": now.minutes(p.ended_at),
            "reported_start": p.reported_start, "reported_end": p.reported_end}


@router.get("/status", summary="Gateway configuration, rooms and recent DICOM traffic")
def status(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    s, gw, now = get_settings(), server.gateway, sim_now(db)
    active = {x.machine_id: x for x in db.scalars(select(ScanSession).where(ScanSession.status == "active")).all()}
    rooms = [{"id": m.id, "ae_title": m.ae_title, "progress_source": m.progress_source,
              "occupied_by": None if m.id not in active else {"exam_id": active[m.id].exam_id,
                                                              "source": active[m.id].source},
              "in_progress": [_step(p, now) for p in M.in_progress_steps(db, m.id)]}
             for m in db.scalars(select(CTMachine).order_by(CTMachine.id)).all()]
    steps = db.scalars(select(PerformedProcedureStep).order_by(PerformedProcedureStep.id.desc()).limit(20)).all()
    msgs = db.scalars(select(IntegrationMessage).where(IntegrationMessage.resource_type.like("DICOM%"))
                      .order_by(IntegrationMessage.id.desc()).limit(20)).all()
    return {
        "enabled": s.dicom_enabled, "listening": bool(gw and gw.running), "error": gw.last_error if gw else None,
        "ae_title": gw.ae_title if gw else s.dicom_ae_title, "host": gw.host if gw else s.dicom_host,
        "port": gw.port if gw else s.dicom_port,
        "allowed_calling_aets": sorted(s.dicom_allowed_aet_set),
        "services": ["Verification SCP", "Modality Worklist Information Model - FIND SCP",
                     "Modality Performed Procedure Step SCP"],
        "rooms": rooms, "recent_steps": [_step(p, now) for p in steps],
        "recent_messages": [{"id": m.id, "kind": m.resource_type, "calling_ae": (m.payload or {}).get("calling_ae"),
                             "valid": m.valid, "errors": m.errors, "at": m.created_at.isoformat()} for m in msgs],
        "note": "Tested with standard DICOM toolkits (pynetdicom, dcm4che, dcmtk), not with a real scanner.",
    }


@router.get("/worklist", summary="What a CT console's Modality Worklist shows (approved schedule only)")
def worklist(station: str | None = Query(None, max_length=16, description="Scheduled Station AE title, e.g. CT2"),
             db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> list[dict]:
    require_department_staff(user)
    return [{"exam_id": e.exam_id, "accession": e.accession, "patient_id": e.patient_id, "protocol": e.protocol_code,
             "protocol_name": e.protocol_name, "contrast": e.contrast, "priority": e.priority,
             "station_ae": e.station_ae, "start": e.start.isoformat(), "sps_status": e.sps_status}
            for e in M.worklist_entries(db, sim_now(db)) if station is None or e.station_ae == station]
