"""One patient case (a referral or an emergency) as the readiness card shows it: facts, timeline and audit.

Reading needs clinical access; reporting, checking against the original and deciding are separate permissions.
A referring-hospital coordinator sees only their own hospital's referrals and no emergency cases.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, ops_write, referring_hospital_id, require
from app.api.v1.transfers import _get as get_transfer
from app.core.errors import Forbidden, NotFound
from app.core.permissions import Perm
from app.core.timeutil import to_local_iso
from app.models import AuditLog, EmergencyCase, Hospital, User
from app.models.readiness import CHANNELS, FACT_KEYS
from app.schemas.requests import Strict, _EventTiming
from app.services import department as D
from app.services import readiness_facts as R
from app.services.audit import audit
from app.services.clock import sim_now
from app.services.transfers import resolve_event_times

router = APIRouter(prefix="/cases", tags=["cases"])
Kind = Literal["transfer", "emergency"]


class ReportBody(_EventTiming):
    value: Any
    channel: Literal[CHANNELS]  # type: ignore[valid-type]
    note: str | None = Field(default=None, max_length=120)


class CheckBody(Strict):
    matches: bool
    original_value: Any | None = None


class DecisionBody(Strict):
    choice: Literal["use", "repeat"]
    reason: str | None = Field(default=None, max_length=200)


class _Case:
    def __init__(self, kind: str, entity, patient, exam, code: str, pathway: str, header: dict) -> None:  # noqa: ANN001
        self.kind, self.entity, self.patient, self.exam = kind, entity, patient, exam
        self.code, self.pathway, self.header = code, pathway, header


def _resolve(db: Session, kind: str, case_id: int, user: User) -> _Case:
    if referring_hospital_id(user) is not None:
        # The case is the receiving CT department's working record; a referring hospital sees its referral's status.
        raise Forbidden("Referring hospitals see their referral's status, not the CT department's case record")
    now = sim_now(db)
    m = now.minutes
    if kind == "transfer":
        tr = get_transfer(db, case_id, user)
        ref = db.get(Hospital, tr.referring_hospital_id)
        eta = tr.manual_eta_at or tr.predicted_arrival_at
        header = {"kind": kind, "id": tr.id, "code": tr.code, "status": tr.status, "urgency": tr.urgency,
                  "pseudo_id": tr.patient.pseudo_id, "from": ref.name if ref else None,
                  "protocol": tr.exam.protocol_code if tr.exam else None,
                  "contrast": tr.exam.contrast if tr.exam else None,
                  "accepting_physician": tr.accepting_physician, "acceptance_channel": tr.acceptance_channel,
                  "eta": m(eta) if eta else None, "eta_source": "staff" if tr.manual_eta_at else "estimated",
                  "arrived": m(tr.arrived_at)}
        return _Case(kind, tr, tr.patient, tr.exam, tr.code, f"referral_{tr.urgency}", header)
    case = db.get(EmergencyCase, case_id)
    if case is None:
        raise NotFound("emergency not found")
    ex = case.exam
    header = {"kind": kind, "id": case.id, "code": case.code, "status": case.status, "type": case.emergency_type,
              "pseudo_id": case.patient.pseudo_id if case.patient else None, "from": case.source,
              "protocol": ex.protocol_code if ex else None, "contrast": ex.contrast if ex else None,
              "eta": m(case.expected_door_at), "eta_source": "staff" if case.prealert_at else None,
              "arrived": m(ex.arrived_at) if ex else None}
    return _Case(kind, case, case.patient, ex, case.code, case.emergency_type, header)


def _audit_rows(db: Session, c: _Case) -> list[AuditLog]:
    entity = "transfer" if c.kind == "transfer" else "emergency_case"
    # Ids are reused after a synthetic day is reset (the audit log is kept), so only rows written since this case
    # and its patient existed belong to it.
    stmt = select(AuditLog).where(or_(
        and_(AuditLog.entity_type == "patient", AuditLog.entity_id == str(c.patient.id),
             AuditLog.action.like("readiness.%"), AuditLog.at >= c.patient.created_at),
        and_(AuditLog.entity_type == entity, AuditLog.entity_id == str(c.entity.id),
             AuditLog.at >= c.entity.created_at),
    )).order_by(AuditLog.id)
    return list(db.scalars(stmt).all())


def _names(db: Session, rows: list[AuditLog]) -> dict[int, str]:
    ids = {r.user_id for r in rows if r.user_id}
    return {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids))).all()} if ids else {}


def _view(db: Session, c: _Case) -> dict:
    rule = D.readiness_rule(db, c.pathway)
    facts = R.facts_for(db, c.patient.id)
    rows = _audit_rows(db, c)
    names = _names(db, rows)
    timeline = []
    for r in rows:
        d = r.detail or {}
        # the department's clock when the row carries it (the audit row's own time is the server's wall clock)
        entered = d.get("recorded_at") or to_local_iso(r.at)
        timeline.append({"what": r.action, "happened_at": d.get("happened_at") or entered, "recorded_at": entered,
                         "by": names.get(r.user_id, r.username), "role": r.role, "how": d.get("channel"), "detail": d})
    return {**c.header, "pathway": c.pathway, "rule": rule,
            "facts": [R.fact_dict(db, k, facts.get(k), rule) for k in FACT_KEYS],
            "outside_imaging_decision": R.decision_dict(db, facts.get("outside_imaging")),
            "timeline": timeline}


@router.get("/{kind}/{case_id}", summary="The readiness card: what is known, who said so, how, and what was checked")
def get_case(kind: Kind, case_id: int, db: Session = Depends(get_db),
             user: User = Depends(require(Perm.READ_CLINICAL))) -> dict:
    c = _resolve(db, kind, case_id, user)
    audit(db, user=user, action="case.view", entity_type="patient", entity_id=c.patient.id, detail={"case": c.code})
    db.commit()
    return _view(db, c)


@router.get("/{kind}/{case_id}/audit", summary="Every recorded change to this case, oldest first")
def case_audit(kind: Kind, case_id: int, db: Session = Depends(get_db),
               user: User = Depends(require(Perm.READ_CLINICAL))) -> dict:
    c = _resolve(db, kind, case_id, user)
    rows = [r for r in _audit_rows(db, c) if r.action != "case.view"]
    names = _names(db, rows)
    return {"items": [{"id": r.id, "at": to_local_iso(r.at), "user": names.get(r.user_id, r.username), "role": r.role,
                       "action": r.action, "detail": r.detail} for r in rows]}


@router.post("/{kind}/{case_id}/readiness/{key}/report", summary="Record what was reported, with its source")
def report_fact(kind: Kind, case_id: int, key: str, body: ReportBody, db: Session = Depends(get_db),
                user: User = Depends(require(Perm.RECORD_READINESS))) -> dict:
    with ops_write():
        c = _resolve(db, kind, case_id, user)
        now = sim_now(db)
        happened, _ = resolve_event_times(now, happened_at=body.happened_at, happened_at_minute=body.happened_at_minute)
        R.report(db, code=c.code, patient=c.patient, exam=c.exam, key=key, value=body.value, channel=body.channel,
                 note=body.note, happened_at=happened, rule=D.readiness_rule(db, c.pathway), user=user, now=now)
        db.commit()
        return _view(db, c)


@router.post("/{kind}/{case_id}/readiness/{key}/check", summary="Check a reported item against the original")
def check_fact(kind: Kind, case_id: int, key: str, body: CheckBody, db: Session = Depends(get_db),
               user: User = Depends(require(Perm.CHECK_READINESS))) -> dict:
    with ops_write():
        c = _resolve(db, kind, case_id, user)
        R.check(db, code=c.code, patient=c.patient, exam=c.exam, key=key, matches=body.matches,
                original_value=body.original_value, rule=D.readiness_rule(db, c.pathway), user=user, now=sim_now(db))
        db.commit()
        return _view(db, c)


@router.post("/{kind}/{case_id}/readiness/{key}/acknowledge",
             summary="Radiologist acknowledges a 'yes' answer or a difference from the original")
def acknowledge_fact(kind: Kind, case_id: int, key: str, db: Session = Depends(get_db),
                     user: User = Depends(require(Perm.CLINICAL_DECISION))) -> dict:
    with ops_write():
        c = _resolve(db, kind, case_id, user)
        R.acknowledge(db, code=c.code, patient=c.patient, exam=c.exam, key=key, rule=D.readiness_rule(db, c.pathway),
                      user=user, now=sim_now(db))
        db.commit()
        return _view(db, c)


@router.post("/{kind}/{case_id}/outside-imaging/decision",
             summary="Radiologist decides whether imaging done elsewhere is used or repeated (a reason to repeat)")
def outside_imaging_decision(kind: Kind, case_id: int, body: DecisionBody, db: Session = Depends(get_db),
                             user: User = Depends(require(Perm.CLINICAL_DECISION))) -> dict:
    with ops_write():
        c = _resolve(db, kind, case_id, user)
        R.decide_outside_imaging(db, code=c.code, patient=c.patient, choice=body.choice, reason=body.reason, user=user,
                                 now=sim_now(db))
        db.commit()
        return _view(db, c)
