"""Live operational simulator over the database (synthetic day, simulated clock).

Plays out synthetic "reality" (SimTruth, ambulance profiles) while all decisions use
predictions only. Event timestamps are exact (not quantised to the tick).

Dispatch rules (per machine, when the room is free):
1. an approved emergency that is ready goes first;
2. otherwise the next READY patient in the approved queue order (urgent before routine);
3. reservation hold: a routine patient is not started if its predicted occupancy would
   overrun the predicted readiness of an approved emergency queued on this machine;
4. dynamic lane assist: an idle room may take a ready, compatible patient from the other
   lane whose projected start there is >= LANE_TOLERANCE later (routine patients only);
5. an active scan is never interrupted; downtime takes effect after the active session.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core import catalog as C
from app.core.config import get_settings
from app.core.timeutil import clock, utcnow
from app.models import (
    CTMachine, EmergencyCase, ExaminationOrder, QueueEntry, ScanSession, SimState, SimTruth, TransferCase,
)
from app.scheduler.state import ed_readiness_min, machine_specs
from app.services import transfers as T
from app.services.clock import SimNow
from app.services.events import emit, log_event
from app.services.modality import flag_overdue
from app.services.notifications import dispatch_pending, notify
from app.services.predictions import emergency_types, iv_in_room_required, predict_exam, record
from app.services.queue import project_queue, snapshot
from app.services.sessions import close_session, mark_scan_started
from app.simulation.synthetic import Truth

DAY_END_MIN = 24 * 60 - 1  # 23:59 hospital time: the simulated day stops here
log = logging.getLogger("smartct.engine")
OPS_LOCK = threading.RLock()  # serialises operational writes (engine ticks + mutating API calls)
PREP_NOTIFY_LEAD_MIN = 15.0
DELAY_NOTIFY_MIN = 20.0
HOLD_QUANTILE = "p50"  # room hold judged on the routine patient's P50; P90 was tested and gave no gain
# (docs/HOSPITAL_FIT.md, section 8; scripts/prealert_effect.py --hold p90)


def _truth(row: SimTruth) -> Truth:
    return Truth(positioning=row.positioning, setup=row.setup, scan_base=row.scan, turnover=row.turnover,
                 iv_in_room=row.iv_in_room, prep=row.prep, lateness=row.arrival_lateness_min)


class StepContext:
    def __init__(self, db: Session, day) -> None:  # noqa: ANN001
        self.db = db
        self.day = day
        self.specs = machine_specs(db)
        self.truth: dict[int, SimTruth] = {t.exam_id: t for t in db.scalars(select(SimTruth)).all()}


def _task_truth(task, truth: SimTruth | None) -> float:  # noqa: ANN001
    if truth is None:
        return task.est_min
    if task.kind == "ed_transport":
        return task.est_min * truth.prep.get("ed_transport", C.PREP["ed_transport"][0]) / C.PREP["ed_transport"][0]
    if task.kind == "gown":
        return truth.prep.get("gown", task.est_min)
    return truth.prep.get(task.kind, task.est_min)


class Engine:
    def __init__(self) -> None:
        self.owner = f"engine-{uuid.uuid4().hex[:8]}"
        self._task: asyncio.Task | None = None
        self.ticks = 0
        self.last_error: str | None = None
        self._calibrated_at = 0

    def reset_learning(self) -> None:
        """Forget continuous-learning progress (a scenario reset starts a new synthetic history)."""
        self._calibrated_at = 0

    # ------------------------------------------------------------------ simulation core ----
    def advance(self, db: Session, minutes: float, *, step: float = 0.25, notify_live: bool = True) -> None:
        st = db.get(SimState, 1)
        if st is None or minutes <= 0:
            return
        ctx = StepContext(db, st.service_day)
        t = st.sim_minute
        target = t + minutes
        while t < target - 1e-9:
            t1 = min(target, t + step)
            self._step(db, ctx, st, t, t1)
            t = t1
            st.sim_minute = round(t1, 6)
        now = SimNow(st.service_day, st.sim_minute)
        db.flush()
        self._maybe_recalibrate(db)
        project_queue(db, now)
        if notify_live:
            self._live_notifications(db, now)
            from app.services.emergency import escalate_overdue_approvals

            escalate_overdue_approvals(db, now)

    def _maybe_recalibrate(self, db: Session, every: int = 8) -> None:
        """Continuous learning: refit baseline calibration from completed sessions every N completions."""
        from sqlalchemy import func

        from app.services.predictions import recalibrate

        n = db.scalar(select(func.count()).select_from(ScanSession).where(ScanSession.status == "completed")) or 0
        if n < self._calibrated_at or n - self._calibrated_at >= every:  # (count drops after a scenario reset)
            recalibrate(db)
            self._calibrated_at = n

    def _step(self, db: Session, ctx: StepContext, st: SimState, t0: float, t1: float) -> None:
        day = st.service_day
        now = SimNow(day, t1)
        self._run_script(db, st, t0, t1)
        # 1. ambulances (simulated GPS) -------------------------------------------------------
        for tr in db.scalars(select(TransferCase).where(TransferCase.status.in_(("accepted", "patient_ready", "departed")))
                             .options(selectinload(TransferCase.exam), selectinload(TransferCase.patient))).all():
            dep = T.planned_departure_due(tr, now, t1)
            if dep is not None:
                T.depart(db, tr=tr, user=None, now=SimNow(day, max(t0, dep)), at_minute=max(t0, dep))
            if tr.status == "departed":
                T.advance_ambulance(db, tr, now, t1)
        exams = db.scalars(select(ExaminationOrder).where(ExaminationOrder.service_day == day)
                           .options(selectinload(ExaminationOrder.prep_tasks), selectinload(ExaminationOrder.patient))).all()
        for ex in exams:
            if ex.id not in ctx.truth:
                row = db.get(SimTruth, ex.id)
                if row is not None:
                    ctx.truth[ex.id] = row
        # 2. arrivals ---------------------------------------------------------------------------
        for ex in exams:
            if ex.status != "scheduled" or ex.is_emergency or ex.category == "TRANSFER" or ex.expected_arrival_at is None:
                continue
            tr_row = ctx.truth.get(ex.id)
            arr = now.minutes(ex.expected_arrival_at) + (tr_row.arrival_lateness_min if tr_row else 0.0)
            if arr <= t1:
                ex.status, ex.arrived_at = "arrived", now.at(max(arr, t0 - 0.25))
        prealerted = [ex for ex in exams if ex.is_emergency and ex.arrived_at is None and ex.expected_arrival_at is not None
                      and ex.status in ("pending_approval", "scheduled")]
        if prealerted:
            from app.services.emergency import mark_arrived

            cases = {c.exam_id: c for c in db.scalars(select(EmergencyCase).where(
                EmergencyCase.exam_id.in_([ex.id for ex in prealerted]))).all()}
            for ex in prealerted:
                tr_row, case = ctx.truth.get(ex.id), cases.get(ex.id)
                if case is None or case.status not in ("received", "proposed", "approved", "rejected"):
                    continue
                arr = now.minutes(ex.expected_arrival_at) + (tr_row.arrival_lateness_min if tr_row else 0.0)
                if arr <= t1:
                    mark_arrived(db, case, now=now, at=max(arr, t0 - 0.25), user=None)
        # 3. preparation (3 prep bays) ------------------------------------------------------------
        self._prep(db, ctx, exams, now, t0, t1)
        # 4. machines -----------------------------------------------------------------------------
        sessions = {s.machine_id: s for s in db.scalars(select(ScanSession).where(ScanSession.status == "active")).all()}
        queue = db.scalars(select(QueueEntry).where(QueueEntry.status == "waiting")).all()
        by_id = {e.id: e for e in exams}
        machines = {m.id: m for m in db.scalars(select(CTMachine)).all()}
        ets = emergency_types(db, [e.id for e in exams if e.is_emergency])
        for mid in sorted(machines):
            self._machine(db, ctx, st, machines[mid], sessions.get(mid), queue, by_id, ets, now, t0, t1)
            if machines[mid].progress_source == "modality":
                flag_overdue(db, machines[mid], SimNow(now.day, t1))

    def _prep(self, db: Session, ctx: StepContext, exams, now: SimNow, t0: float, t1: float) -> None:  # noqa: ANN001
        bays: dict[int, float] = {i: t0 for i in range(1, C.PREP_BAY_COUNT + 1)}
        for ex in exams:
            for task in ex.prep_tasks:
                if task.uses_bay and task.status == "in_progress" and task.bay:
                    end = now.minutes(task.started_at) + _task_truth(task, ctx.truth.get(ex.id)) + C.BAY_OVERHEAD_MIN
                    bays[task.bay] = max(bays[task.bay], end)
        # An emergency awaiting approval of its routing is already being made CT-ready in the ED (IV line, screen,
        # kidney function); only the transport to the room waits for the approval.
        active = [e for e in exams if e.status in ("arrived", "preparing")
                  or (e.is_emergency and e.status == "pending_approval" and e.arrived_at is not None)]
        active.sort(key=lambda e: (e.priority, e.arrived_at))
        for ex in active:
            truth = ctx.truth.get(ex.id)
            awaiting = ex.status == "pending_approval"
            done_times = [now.minutes(t.completed_at) for t in ex.prep_tasks if t.status == "done" and t.completed_at]
            cursor = max(done_times + [now.minutes(ex.arrived_at) or t0])
            for task in ex.prep_tasks:
                if task.status in ("done", "waived"):
                    continue
                if awaiting and task.kind == "ed_transport":
                    break
                dur = _task_truth(task, truth)
                if task.status == "pending":
                    start = cursor
                    if task.uses_bay:
                        bay = min(bays, key=lambda b: bays[b])
                        start = max(cursor, bays[bay])
                        if start > t1:
                            break
                        task.bay = bay
                    if start > t1:
                        break
                    task.status, task.started_at = "in_progress", now.at(start)
                    if ex.status == "arrived" and task.kind != "ed_transport":
                        ex.status = "preparing"
                    if task.uses_bay:
                        bays[task.bay] = start + dur + C.BAY_OVERHEAD_MIN
                end = now.minutes(task.started_at) + dur + (C.BAY_OVERHEAD_MIN if task.uses_bay else 0.0)
                if end > t1:
                    break
                task.status, task.completed_at, task.actual_min = "done", now.at(end), round(dur, 3)
                ex.active_prep_min = round((ex.active_prep_min or 0.0) + dur, 3)
                cursor = end
            if not awaiting and all(t.status in ("done", "waived") or not t.required for t in ex.prep_tasks):
                ready = max([now.minutes(t.completed_at) for t in ex.prep_tasks if t.completed_at] +
                            [now.minutes(ex.arrived_at) or t0])
                ex.status, ex.ready_at = "ready", now.at(ready)
                if ex.category == "TRANSFER":
                    tr = db.scalars(select(TransferCase).where(TransferCase.exam_id == ex.id)).first()
                    if tr is not None and tr.status == "arrived":
                        tr.status, tr.ct_ready_at, tr.ct_ready_recorded_at = "ct_ready", ex.ready_at, now.utc
                        log_event(db, day=now.day, sim_at=ex.ready_at, recorded_at=now.utc, kind="transfer.ct_ready",
                                  category="transfer", exam_id=ex.id,
                                  message=f"{tr.code} CT-ready (internal prep complete)",
                                  payload={"transfer_id": tr.id, "referring_hospital_id": tr.referring_hospital_id})

    def _start(self, db: Session, ctx: StepContext, st: SimState, m: CTMachine, q: QueueEntry, ex: ExaminationOrder,
               ets: dict, now: SimNow, tau: float, lane_assist: bool) -> ScanSession:
        spec = ctx.specs[m.id]
        last = db.scalars(select(ExaminationOrder).where(ExaminationOrder.assigned_machine_id == m.id,
                                                         ExaminationOrder.room_out_at.is_not(None))
                          .order_by(ExaminationOrder.room_out_at.desc()).limit(1)).first()
        co = C.changeover_min(spec, last.protocol_code if last else None, last.contrast if last else None,
                              ex.protocol_code, ex.contrast)
        room_in = tau + co
        pred = predict_exam(ex, ex.patient, m.id, ets.get(ex.id))
        sess = ScanSession(exam_id=ex.id, machine_id=m.id, status="active", room_in_at=now.at(room_in),
                           predicted_p50=round(pred.p50, 3), predicted_p90=round(pred.p90, 3))
        db.add(sess)
        from_machine = q.machine_id
        ex.status, ex.room_in_at, ex.assigned_machine_id = "in_room", now.at(room_in), m.id
        q.status = "in_progress"
        if lane_assist:
            q.machine_id, q.lane_assist = m.id, True
            ex.rerouted_count += 1
            log_event(db, day=now.day, sim_at=now.at(tau), kind="queue.lane_assist", category="queue",
                      machine_id=m.id, exam_id=ex.id,
                      message=f"Dynamic lane assist: {ex.patient.pseudo_id} moved {from_machine} → {m.id} "
                              f"(ready, compatible, would wait ≥ {C.LANE_TOLERANCE_MIN:.0f} min)")
        record(db, exam=ex, pred=pred, sim_at=now.at(room_in), inputs={"machine": m.id, "protocol": ex.protocol_code,
                                                                       "contrast": ex.contrast})
        tag = " (EMERGENCY)" if ex.is_emergency else ""
        log_event(db, day=now.day, sim_at=now.at(room_in), kind="queue.room_in", category="queue", machine_id=m.id,
                  exam_id=ex.id, message=f"{ex.patient.pseudo_id} room-in {m.id} · {C.PROTOCOLS[ex.protocol_code]['name']}"
                                         f"{' +C' if ex.contrast else ''}{tag}")
        db.flush()
        return sess

    def _machine(self, db: Session, ctx: StepContext, st: SimState, m: CTMachine, sess: ScanSession | None,
                 queue: list[QueueEntry], by_id: dict[int, ExaminationOrder], ets: dict, now: SimNow,
                 t0: float, t1: float) -> None:
        spec = ctx.specs[m.id]
        free_t = t0
        for _ in range(12):  # bounded: several short exams may complete within one step
            if sess is not None and sess.source == "modality":
                # Scanner-driven (MPPS): only the scanner starts and ends a scan; the room closes after the
                # estimated turnover once the scanner has reported COMPLETED.
                room_out = self._close_after_turnover(db, m, sess, by_id, ets, queue, now, t1)
                if room_out is None:
                    break
                sess, free_t = None, room_out
                continue
            if sess is not None:
                ex = by_id.get(sess.exam_id) or db.get(ExaminationOrder, sess.exam_id)
                tr = ctx.truth.get(ex.id)
                if tr is None:
                    break
                occ = _truth(tr).occupancy(spec, ex.protocol_code, iv_in_room=iv_in_room_required(ex, ex.patient))
                room_in = now.minutes(sess.room_in_at)
                scan_start = room_in + occ["positioning"] + occ["setup"]
                scan_end = scan_start + occ["scan"]
                room_out = scan_end + occ["turnover"]
                if ex.status == "in_room" and scan_start <= t1:
                    mark_scan_started(db, ex, sess, now=now, at=scan_start, machine_id=m.id)
                if ex.status == "scanning" and scan_end <= t1:
                    ex.status, ex.scan_end_at, sess.scan_end_at = "turnover", now.at(scan_end), now.at(scan_end)
                if room_out <= t1:
                    close_session(db, ex, sess, now=now, machine_id=m.id, room_in=room_in, scan_end=scan_end,
                                  room_out=room_out, phases=occ, queue=queue)
                    sess = None
                    free_t = room_out
                    continue
                break
            # room free -------------------------------------------------------------------------
            if m.status != "available" or m.progress_source == "modality":
                break  # a scanner-driven room is started by its scanner (MPPS), never by the simulation
            tau = max(t0, free_t)
            mine = [q for q in queue if q.machine_id == m.id and q.status == "waiting" and q.exam_id in by_id]
            pending_em = [q for q in mine if by_id[q.exam_id].is_emergency and by_id[q.exam_id].status != "ready"]
            pick = self._pick(mine, by_id, now, tau, t1)
            lane = False
            if pick is None and st.lane_assist:
                pick = self._lane_candidate(m.id, ctx, queue, by_id, now, tau)
                lane = pick is not None
            if pick is None:
                break
            q, start_at = pick
            ex = by_id[q.exam_id]
            if pending_em and not ex.is_emergency:
                r_e = min(self._predicted_ready(by_id[p.exam_id], now, t1) for p in pending_em)
                occupancy = (ex.est_p90 if HOLD_QUANTILE == "p90" else ex.est_p50) or 10.0
                if start_at + occupancy > r_e:
                    break  # reservation hold for the approved emergency
            sess = self._start(db, ctx, st, m, q, ex, ets, now, start_at, lane)

    @staticmethod
    def _close_after_turnover(db: Session, m: CTMachine, sess: ScanSession, by_id: dict[int, ExaminationOrder],
                              ets: dict, queue: list[QueueEntry], now: SimNow, t1: float) -> float | None:
        ex = by_id.get(sess.exam_id) or db.get(ExaminationOrder, sess.exam_id)
        if ex.status != "turnover" or sess.scan_end_at is None:
            return None  # the scanner has not reported the end of the scan
        turnover = predict_exam(ex, ex.patient, m.id, ets.get(ex.id)).phases.get("turnover", {}).get("p50", 2.5)
        scan_end = now.minutes(sess.scan_end_at)
        room_out = scan_end + turnover
        if room_out > t1:
            return None
        close_session(db, ex, sess, now=now, machine_id=m.id, room_in=now.minutes(sess.room_in_at),
                      scan_end=scan_end, room_out=room_out, queue=queue, note=" · scanner MPPS, turnover estimated",
                      phases={"positioning": None, "setup": None, "turnover": turnover,
                              "scan": scan_end - now.minutes(sess.scan_start_at)})
        return room_out

    @staticmethod
    def _predicted_ready(ex: ExaminationOrder, now: SimNow, t1: float) -> float:
        """When an approved emergency is expected at its room: in transit, or after its arrival (announced for a
        pre-alert), the ED readiness work still to do and the transport."""
        task = next((t for t in ex.prep_tasks if t.kind == "ed_transport"), None)
        if task is not None and task.started_at is not None:
            return now.minutes(task.started_at) + task.est_min
        base = ex.arrived_at or ex.expected_arrival_at
        if task is None or base is None:
            return t1 + 5.0
        return max(now.minute, now.minutes(base)) + ed_readiness_min(ex, now) + task.est_min

    @staticmethod
    def _pick(mine: list[QueueEntry], by_id: dict, now: SimNow, tau: float, t1: float):  # noqa: ANN205
        ready = []
        for q in mine:
            ex = by_id[q.exam_id]
            if ex.status != "ready" or ex.ready_at is None:
                continue
            r = now.minutes(ex.ready_at)
            if r <= t1:
                ready.append((max(tau, r), 0 if ex.is_emergency else 1, ex.priority, q.position, q))
        if not ready:
            return None
        # An approved emergency that is ready within this step goes first, even if a routine patient was ready a
        # few seconds earlier in the step: the room was being held for it, and it starts when it is ready.
        ems = [r for r in ready if r[1] == 0]
        if ems:
            best = min(ems, key=lambda r: (r[0], r[2], r[3]))
            return best[4], best[0]
        earliest = min(r[0] for r in ready)
        now_ready = [r for r in ready if r[0] <= earliest + 1e-9]
        best = min(now_ready, key=lambda r: (r[1], r[2], r[3]))
        return best[4], best[0]

    def _lane_candidate(self, mid: str, ctx: StepContext, queue: list[QueueEntry], by_id: dict, now: SimNow,
                        tau: float):  # noqa: ANN205
        spec = ctx.specs[mid]
        best = None
        for q in queue:
            if q.machine_id == mid or q.status != "waiting" or q.exam_id not in by_id:
                continue
            ex = by_id[q.exam_id]
            if ex.is_emergency or ex.status != "ready" or ex.ready_at is None or now.minutes(ex.ready_at) > tau:
                continue
            ok, _ = C.compatibility(spec, protocol=ex.protocol_code, contrast=ex.contrast, category=ex.patient.category,
                                    mobility=ex.patient.mobility, weight_kg=C.planning_weight(ex.patient.weight_kg))
            ps = now.minutes(q.projected_start_at) if q.projected_start_at else tau
            if ok and ps >= tau + C.LANE_TOLERANCE_MIN:
                key = (ex.priority, ps)
                if best is None or key < best[0]:
                    best = (key, q)
        return (best[1], tau) if best else None

    # ------------------------------------------------------------------ scripted scenario ----
    def _run_script(self, db: Session, st: SimState, t0: float, t1: float) -> None:
        script = [dict(i) for i in (st.script or [])]  # copy: in-place JSON mutation is not change-tracked
        changed = False
        for item in script:
            if item.get("done") or item["at"] > t1:
                continue
            if item.get("condition"):
                if not self._condition_met(db, st, item["condition"], t1):
                    if t1 - item["at"] > item.get("max_wait", 90):
                        item["condition"] = None  # give up waiting; run unconditionally
                    continue
            self._execute(db, st, item, SimNow(st.service_day, max(t0, min(t1, item["at"])) if not item.get("condition") else t1))
            item["done"] = True
            changed = True
        if changed:
            st.script = script
            flag_modified(st, "script")

    def _condition_met(self, db: Session, st: SimState, cond: str, t1: float) -> bool:
        from app.scheduler.emergency import analyse
        from app.scheduler.state import build_state
        from app.scheduler.types import Job, JobDuration

        now = SimNow(st.service_day, t1)
        state = build_state(db, now)
        prof = C.EMERGENCY_PROFILES["stroke"]
        durs = {m: JobDuration(8, 9, 11, 4) for m in state.machines}
        job = Job(exam_id=-1, label="probe", protocol=prof["protocol"], contrast=True, priority=1, category="ER",
                  mobility="stretcher", isolation=False, weight_kg=75, release=t1, durations=durs,
                  preferred_machine="CT-2", is_emergency=True, door_at=t1)
        return analyse(job, state.machines, t1).case_type == cond

    def _execute(self, db: Session, st: SimState, item: dict, now: SimNow) -> None:
        from app.models import User
        from app.services import emergency as E
        from app.services import machines as M
        from app.services import schedule as S

        def user(name: str) -> User | None:
            return db.scalars(select(User).where(User.username == name)).first()

        action, args = item["action"], item.get("args", {})
        if action == "emergency":
            extra = {k: args[k] for k in ("eta_min", "source", "iv_in_situ", "contrast_screened", "egfr_available")
                     if k in args}
            case, plan = E.create_emergency(db, user=user("er.staff"), emergency_type=args.get("type", "stroke"), now=now,
                                            **extra)
            if item.get("auto_approve"):
                S.approve(db, plan_id=plan.id, user=user("radtech"), expected_version=None, now=now,
                          comment="Synthetic history: approved by on-duty radiologic technologist (seeded scenario)")
        elif action == "transfer_traffic":
            tr = db.scalars(select(TransferCase).where(TransferCase.code == args["code"])).first()
            if tr is not None and tr.status == "departed":
                T.report_traffic(db, tr=tr, delay_min=args.get("delay", 12.0), now=now, user=None)
        elif action == "transfer":
            tr = T.create_transfer(db, user=user("coordinator.a"), now=now, via="scenario", **args)
            if item.get("auto_accept"):
                plan = T.accept(db, tr=tr, user=user("coordinator.b"), now=now,
                                accepting_physician="Dr. Somchai (synthetic)")
                if item.get("auto_approve"):
                    S.approve(db, plan_id=plan.id, user=user("radtech"), expected_version=None, now=now,
                              comment="Synthetic history (seeded scenario)")
        elif action == "machine_status":
            _, plan = M.set_status(db, machine_id=args["machine_id"], status=args["status"], reason=args.get("reason"),
                                   expected_minutes=args.get("minutes"), user=user("radtech"), now=now)
            if plan is not None and item.get("auto_approve"):
                S.approve(db, plan_id=plan.id, user=user("radtech"), expected_version=None, now=now,
                          comment="Synthetic history (seeded scenario)")
        db.flush()

    # ------------------------------------------------------------------ notifications -------
    def _live_notifications(self, db: Session, now: SimNow) -> None:
        t = now.minute
        rows = db.execute(select(QueueEntry, ExaminationOrder).join(ExaminationOrder, ExaminationOrder.id == QueueEntry.exam_id)
                          .where(QueueEntry.status == "waiting")).all()
        for q, ex in rows:
            ps = now.minutes(q.projected_start_at)
            if ps is None or ex.is_emergency:
                continue
            if ps - t <= PREP_NOTIFY_LEAD_MIN and ex.status in ("scheduled", "arrived", "preparing"):
                pending = [k.kind.replace("_", " ") for k in ex.prep_tasks if k.required and k.status != "done"]
                what = "not yet arrived" if ex.status == "scheduled" else f"pending: {', '.join(pending) or 'checks'}"
                notify(db, kind="prep.incomplete", audience="staff", severity="warning",
                       title=f"{ex.patient.pseudo_id}: preparation incomplete for ~{clock(ps)} slot",
                       body=f"{q.machine_id} around {clock(ps)}; {what}. Consider calling the next ready patient.",
                       dedup_key=f"prep:{ex.id}", sim_at=now.utc, exam_id=ex.id, window_min=90)
            planned = now.minutes(q.planned_start_at)
            if planned is not None and ex.category in ("OPD", "IPD") and ps - planned >= DELAY_NOTIFY_MIN:
                delay_band = int((ps - planned) // DELAY_NOTIFY_MIN) * int(DELAY_NOTIFY_MIN)
                notify(db, kind="appointment.delayed", audience="opd" if ex.category == "OPD" else "ipd",
                       severity="warning", title=f"{ex.patient.pseudo_id}: CT running ~{delay_band}+ min late",
                       body=f"Expected room-in now ~{clock(ps)} on {q.machine_id} (was {clock(planned)}).",
                       dedup_key=f"delay:{ex.id}", sim_at=now.utc, exam_id=ex.id, window_min=600)

    # ------------------------------------------------------------------ real-time loop -----
    def acquire_lease(self, db: Session, ttl_s: float = 15.0) -> bool:
        now = utcnow()
        res = db.execute(update(SimState).where(SimState.id == 1).where(
            (SimState.lease_owner == self.owner) | (SimState.lease_owner.is_(None)) | (SimState.lease_until < now)
        ).values(lease_owner=self.owner, lease_until=now + timedelta(seconds=ttl_s)))
        return res.rowcount == 1

    def end_day(self, db: Session, st: SimState) -> None:
        """The simulated service day is over: stop the clock (so clients show it paused, not frozen) and say so."""
        st.running = False
        now = SimNow(st.service_day, st.sim_minute)
        log_event(db, day=st.service_day, sim_at=now.utc, kind="simulation.day_ended", category="system",
                  message=f"Simulated service day ended at {clock(st.sim_minute)} — clock stopped; reset to start a new day")

    def tick(self, real_dt: float) -> None:
        from app.database.session import SessionLocal
        from app.websocket.hub import hub

        with OPS_LOCK:
            db = SessionLocal()
            try:
                st = db.get(SimState, 1)
                if st is None or not self.acquire_lease(db):
                    db.rollback()
                    return
                db.refresh(st)
                if st.running and st.sim_minute < DAY_END_MIN:
                    self.advance(db, min(st.speed * real_dt / 60.0, DAY_END_MIN - st.sim_minute), step=0.25)
                if st.running and st.sim_minute >= DAY_END_MIN:
                    self.end_day(db, st)
                dispatch_pending(db)
                if hub.has_listeners and (st.running or self.ticks % 5 == 0):  # clients in any process
                    emit(db, {"type": "snapshot", "data": snapshot(db, SimNow(st.service_day, st.sim_minute),
                                                                   project=False, clinical=False)})
                db.commit()
                self.ticks += 1
                self.last_error = None
            except Exception as exc:  # noqa: BLE001 - keep the loop alive, report via /health
                db.rollback()
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.exception("engine tick failed")
            finally:
                db.close()

    async def run(self) -> None:
        s = get_settings()
        last = time.monotonic()
        while True:
            await asyncio.sleep(s.sim_tick_seconds)
            now = time.monotonic()
            dt, last = now - last, now
            await asyncio.to_thread(self.tick, min(dt, 5.0))

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


engine = Engine()
