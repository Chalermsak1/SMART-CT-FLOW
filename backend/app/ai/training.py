"""Training data for the duration model: synthetic ground truth + completed operational sessions."""

from __future__ import annotations

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.duration import DurationInput
from app.core import catalog as C
from app.models import EmergencyCase, ExaminationOrder, Patient, ScanSession
from app.services.predictions import duration_input
from app.simulation.synthetic import generate_cohort, generate_emergencies

def synthetic_dataset(n: int, seed: int = 7) -> tuple[list[DurationInput], np.ndarray]:
    """Labelled room-occupancy samples drawn from the synthetic ground-truth generator (same as the simulator)."""
    rng = np.random.default_rng(seed)
    specs = C.default_machine_specs()
    exams = []
    for chunk, start in enumerate(range(0, n, 1000)):  # generators produce at most 1000 patients per day
        size = min(1000, n - start)
        n_em = max(1, int(round(size * 0.08)))
        exams += generate_cohort(size - n_em, seed * 1009 + chunk) + generate_emergencies(n_em, seed * 1013 + chunk)
    xs, ys = [], []
    for ex in exams:
        p = ex.patient
        ok = [m for m, sp in specs.items()
              if C.compatibility(sp, protocol=ex.protocol, contrast=ex.contrast, category=p.category,
                                 mobility=p.mobility, weight_kg=p.weight_kg)[0]]
        if not ok:
            continue
        mid = str(rng.choice(ok))
        iv_in_room = bool(ex.contrast and not p.iv_in_situ and not ex.emergency_type and rng.random() < 0.2)
        y = ex.truth.occupancy(specs[mid], ex.protocol, iv_in_room=iv_in_room)["total"]
        xs.append(DurationInput(protocol=ex.protocol, contrast=ex.contrast, mobility=p.mobility, category=p.category,
                                isolation=p.isolation, machine_id=mid, iv_in_room=iv_in_room,
                                emergency_type=ex.emergency_type, prior_room_min=p.prior_room_min,
                                weight_kg=p.weight_kg))
        ys.append(y)
    return xs, np.array(ys, dtype=float)


def operational_dataset(db: Session) -> tuple[list[DurationInput], np.ndarray]:
    """Completed scan sessions from the operational database (simulated history)."""
    rows = db.execute(
        select(ScanSession, ExaminationOrder, Patient)
        .join(ExaminationOrder, ExaminationOrder.id == ScanSession.exam_id)
        .join(Patient, Patient.id == ExaminationOrder.patient_id)
        .where(ScanSession.status == "completed", ScanSession.total_room_min.is_not(None))
    ).all()
    em = {c.exam_id: c.emergency_type for c in db.scalars(select(EmergencyCase)).all()}
    xs, ys = [], []
    for sess, ex, p in rows:
        x = duration_input(ex, p, sess.machine_id, em.get(ex.id))
        xs.append(x)
        ys.append(sess.total_room_min)
    return xs, np.array(ys, dtype=float)
