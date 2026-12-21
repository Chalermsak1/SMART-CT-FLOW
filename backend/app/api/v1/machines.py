"""CT machines, capabilities, live queue and snapshot."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import (
    IdempotencyKey, can_read_clinical, ops_write, referring_hospital_id, require, require_department_staff,
)
from app.core import catalog as C
from app.core.errors import Conflict, NotFound
from app.core.permissions import Perm
from app.database.session import get_db
from app.models import CTMachine, MachineCapability, SimState, User
from app.schemas.requests import (
    CapabilityUpdate, LaneAssistRequest, MachineSettingsUpdate, MachineSourceUpdate, MachineStatusUpdate, RoomCreate,
    RoomRelease,
)
from app.services import idempotency as I
from app.services import machines as M
from app.integrations.dicom import server as dicom_server
from app.services import modality as MOD
from app.services.audit import audit
from app.services.clock import sim_now
from app.services.queue import snapshot
from app.services.schedule import plan_summary

router = APIRouter()


def machine_dict(m: CTMachine, now) -> dict:  # noqa: ANN001
    return {"id": m.id, "name": m.name, "lane": m.lane, "status": m.status, "speed_factor": m.speed_factor,
            "icu_capable": m.icu_capable, "max_weight_kg": m.max_weight_kg, "injector": m.injector,
            "injector_prime_min": m.injector_prime_min, "transport_from_ed_min": m.transport_from_ed_min,
            "staff_ready": m.staff_ready, "down_reason": m.down_reason, "down_since": now.minutes(m.down_since),
            "ae_title": m.ae_title, "progress_source": m.progress_source,
            "down_until": now.minutes(m.down_until), "row_version": m.row_version, "reference": m.id in C.REFERENCE_ROOMS,
            "capabilities": [{"protocol": c.protocol_code, "supported": c.supported,
                              "contrast_supported": c.contrast_supported, "setup_extra_min": c.setup_extra_min,
                              "preferred": c.preferred} for c in m.capabilities]}


@router.get("/machines", tags=["machines"])
def list_machines(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> list[dict]:
    require_department_staff(user)
    now = sim_now(db)
    return [machine_dict(m, now) for m in db.scalars(select(CTMachine).options(selectinload(CTMachine.capabilities))
                                                     .order_by(CTMachine.id)).all()]


@router.post("/machines", tags=["machines"], status_code=201,
             summary="Add a CT room: it works like its lane's reference room (department settings, audited)")
def add_machine(body: RoomCreate, db: Session = Depends(get_db),
                user: User = Depends(require(Perm.MANAGE_DEPARTMENT))) -> dict:
    with ops_write():
        now = sim_now(db)
        m = M.add_room(db, room=body.model_dump(), user=user, now=now)
        db.commit()
        db.refresh(m)
        return machine_dict(m, now)


@router.delete("/machines/{machine_id}", tags=["machines"], status_code=204,
               summary="Remove an added room that was never used (otherwise take it out of service)")
def remove_machine(machine_id: str, db: Session = Depends(get_db),
                   user: User = Depends(require(Perm.MANAGE_DEPARTMENT))) -> Response:
    with ops_write():
        M.remove_room(db, machine_id=machine_id, user=user, now=sim_now(db))
        db.commit()
        return Response(status_code=204)


@router.get("/machines/{machine_id}", tags=["machines"])
def get_machine(machine_id: str, db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    m = db.get(CTMachine, machine_id)
    if m is None:
        raise NotFound("machine not found")
    now = sim_now(db)
    snap = snapshot(db, now, events_limit=0, project=False)
    live = next((x for x in snap["machines"] if x["id"] == machine_id), None)
    return {**machine_dict(m, now), "live": live, "queue": snap["queue"].get(machine_id, [])}


@router.put("/machines/{machine_id}/status", tags=["machines"])
def set_machine_status(machine_id: str, body: MachineStatusUpdate, idem: str | None = IdempotencyKey,
                       db: Session = Depends(get_db), user: User = Depends(require(Perm.MANAGE_MACHINES))) -> dict:
    with ops_write():
        payload = body.model_dump()
        cached = I.lookup(db, key=idem, user_id=user.id, scope=f"machine-status:{machine_id}", payload=payload)
        if cached:
            return cached["body"] | {"idempotent_replay": True}
        now = sim_now(db)
        m, plan = M.set_status(db, machine_id=machine_id, status=body.status, reason=body.reason,
                               expected_minutes=body.expected_minutes, user=user, now=now,
                               expected_row_version=body.expected_row_version)
        db.flush()
        out = {"machine": machine_dict(m, now), "proposed_plan": plan_summary(plan) if plan else None}
        I.store(db, key=idem, user_id=user.id, scope=f"machine-status:{machine_id}", payload=payload, status_code=200, body=out)
        db.commit()
        return out


@router.put("/machines/{machine_id}/progress-source", tags=["machines"],
            summary="Hand a room to its scanner (DICOM worklist + MPPS) or back to the simulation")
def set_progress_source(machine_id: str, body: MachineSourceUpdate, db: Session = Depends(get_db),
                        user: User = Depends(require(Perm.MANAGE_MACHINES))) -> dict:
    if body.source == "modality" and not dicom_server.listening():
        raise Conflict("The DICOM gateway is not listening (SMARTCT_DICOM_ENABLED), so no scanner could start a "
                       "patient in this room; it stays simulated")
    with ops_write():
        now = sim_now(db)
        m = MOD.set_progress_source(db, machine_id=machine_id, source=body.source, user=user, now=now)
        out = {"machine": machine_dict(m, now)}
        db.commit()
        return out


@router.put("/machines/{machine_id}/settings", tags=["machines"],
            summary="A room's local facts: ED transport time, staff on site, injector priming, weight limit, ICU")
def update_settings(machine_id: str, body: MachineSettingsUpdate, db: Session = Depends(get_db),
                    user: User = Depends(require(Perm.MANAGE_MACHINES))) -> dict:
    with ops_write():
        now = sim_now(db)
        m = M.update_settings(db, machine_id=machine_id, changes=body.model_dump(exclude={"expected_row_version"}),
                              expected_row_version=body.expected_row_version, user=user, now=now)
        db.commit()
        db.refresh(m)
        return machine_dict(m, now)


@router.post("/machines/{machine_id}/release", tags=["machines"],
             summary="Room free: release a scanner-driven room whose scanner never reported the end")
def release_room(machine_id: str, body: RoomRelease, db: Session = Depends(get_db),
                 user: User = Depends(require(Perm.MANAGE_MACHINES))) -> dict:
    with ops_write():
        out = MOD.release_room(db, machine_id=machine_id, exam_id=body.exam_id, outcome=body.outcome, user=user,
                               now=sim_now(db))
        db.commit()
        return out


@router.put("/machines/{machine_id}/capabilities", tags=["machines"])
def update_capability(machine_id: str, body: CapabilityUpdate, db: Session = Depends(get_db),
                      user: User = Depends(require(Perm.MANAGE_MACHINES))) -> dict:
    with ops_write():
        m = db.get(CTMachine, machine_id)
        if m is None:
            raise NotFound("machine not found")
        cap = db.scalars(select(MachineCapability).where(MachineCapability.machine_id == machine_id,
                                                         MachineCapability.protocol_code == body.protocol)).first()
        if cap is None:
            cap = MachineCapability(machine_id=machine_id, protocol_code=body.protocol)
            db.add(cap)
        cap.supported, cap.contrast_supported = body.supported, body.contrast_supported
        cap.setup_extra_min, cap.preferred = body.setup_extra_min, body.preferred
        audit(db, user=user, action="machine.capability", entity_type="machine", entity_id=machine_id, detail=body.model_dump())
        db.commit()
        db.refresh(m)
        return machine_dict(m, sim_now(db))


@router.get("/queue", tags=["queue"])
def get_queue(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    require_department_staff(user)
    now = sim_now(db)
    snap = snapshot(db, now, events_limit=0, project=False, clinical=can_read_clinical(user))
    return {"clock": snap["clock"], "schedule": snap["schedule"], "queue": snap["queue"],
            "machines": [{k: m[k] for k in ("id", "phase", "status", "queue_length", "available_at", "available_p90")}
                         for m in snap["machines"]]}


@router.get("/queue/snapshot", tags=["queue"], summary="Complete live operations state (machines, queue, prep, transfers, KPIs, events)")
def get_snapshot(db: Session = Depends(get_db), user: User = Depends(require(Perm.READ_OPERATIONS))) -> dict:
    return snapshot(db, sim_now(db), project=False, clinical=can_read_clinical(user),
                    referring_hospital_id=referring_hospital_id(user))


@router.put("/queue/lane-assist", tags=["queue"], summary="Enable/disable dynamic lane assist (routine patients only)")
def set_lane_assist(body: LaneAssistRequest, db: Session = Depends(get_db), user: User = Depends(require(Perm.OPERATE_QUEUE))) -> dict:
    with ops_write():
        st = db.get(SimState, 1)
        st.lane_assist = body.enabled
        audit(db, user=user, action="queue.lane_assist", entity_type="queue", entity_id="lane_assist",
              detail={"enabled": body.enabled})
        db.commit()
        return {"lane_assist": st.lane_assist}
