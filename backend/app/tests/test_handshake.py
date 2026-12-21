"""The referral message out and the pasted reply in: built from the department's rules, read by fixed rules, saved
only for the fields a person confirmed, and never into the wrong patient's case."""

from __future__ import annotations

from app.models import AuditLog, Patient, TransferCase
from app.tests.conftest import seed

REPLY = """{code}
ออกจาก รพ. เวลา: {departed}
เคยแพ้/มีปฏิกิริยาต่อสารทึบรังสี: ไม่มี
โรคไต / ฟอกไต / ไตวายเฉียบพลัน: ไม่ทราบ
eGFR: 58  วันที่ตรวจ: 15 ธ.ค.
IV: เบอร์ 20 ตำแหน่ง แขนซ้าย
น้ำหนัก: 72 กก.
CT ที่ทำแล้ว: มี เวลา 13:10 (CD)"""


def _referral(api, db, urgency="urgent", protocol="cta", contrast=True) -> TransferCase:
    r = api("coordinator.a", "POST", "transfers", json={"referring_code": "HOSP-A", "protocol": protocol,
                                                         "contrast": contrast, "urgency": urgency})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    r = api("coordinator.b", "POST", f"transfers/{tid}/accept", json={"accepting_physician": "Dr. Test (synthetic)"})
    assert r.status_code == 200, r.text
    db.expire_all()
    return db.get(TransferCase, tid)


def _now_hhmm(api) -> str:
    m = api("admin", "GET", "simulation/state").json()["sim_minute"]
    m = max(0, int(m) - 5)
    return f"{m // 60:02d}:{m % 60:02d}"


def test_outbound_message_follows_the_pathway_rule(api, engine, db):
    seed()
    tr = _referral(api, db, urgency="urgent")
    msg = api("coordinator.b", "GET", f"transfers/{tr.id}/message").json()["message"]
    assert tr.code in msg
    assert "eGFR ล่าสุดพร้อมวันที่ตรวจ" in msg and "ไม่ต้องรอผล eGFR" not in msg
    assert "ขอเปิด IV" not in msg  # no IV request text set
    assert msg.rstrip().endswith("CT ที่ทำแล้ว: ไม่มี / มี เวลา __:__ (CD / Imaging Hub)")
    cur = api("radiologist", "GET", "department/settings").json()
    r = api("radiologist", "PUT", "department/settings", json={
        "readiness_rules": {"referral_urgent": {"await_egfr": False, "hold_until": "reported"}},
        "iv_request_text": "เบอร์ 18 ข้อพับแขนขวา", "expected_version": cur["row_version"]})
    assert r.status_code == 200, r.text
    try:
        msg = api("coordinator.b", "GET", f"transfers/{tr.id}/message").json()["message"]
        assert "ไม่ต้องรอผล eGFR" in msg
        assert "ขอเปิด IV: เบอร์ 18 ข้อพับแขนขวา" in msg
    finally:
        cur = api("radiologist", "GET", "department/settings").json()
        api("radiologist", "PUT", "department/settings", json={"readiness_rules": cur["readiness_rule_defaults"],
                                                               "iv_request_text": "",
                                                               "expected_version": cur["row_version"]})


def test_message_uses_referral_code_not_patient_identity(api, engine, db):
    seed()
    tr = _referral(api, db)
    msg = api("coordinator.b", "GET", f"transfers/{tr.id}/message").json()["message"]
    assert tr.code in msg
    assert tr.patient.pseudo_id not in msg


def test_marking_sent_is_recorded_with_the_channel(api, engine, db):
    seed()
    tr = _referral(api, db)
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/message/sent", json={"channel": "line"})
    assert r.status_code == 200, r.text
    rows = db.query(AuditLog).filter(AuditLog.action == "referral.message_sent", AuditLog.entity_id == str(tr.id)).all()
    assert rows and rows[-1].detail["channel"] == "line"


def test_reply_for_another_patient_is_refused_and_nothing_saved(api, engine, db):
    seed()
    tr = _referral(api, db)
    other = _referral(api, db)
    text = REPLY.format(code=other.code, departed="__:__")
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/reply/preview", json={"text": text})
    assert r.status_code == 409 and other.code in r.text
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/reply", json={"text": text, "confirm": ["weight"]})
    assert r.status_code == 409
    view = api("nurse", "GET", f"cases/transfer/{tr.id}").json()
    assert all(f["state"] in ("not_known", "not_awaited") for f in view["facts"])
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/reply/preview", json={"text": "ok ส่งแล้วครับ"})
    assert r.status_code == 422


def test_preview_reads_without_saving(api, engine, db):
    seed()
    tr = _referral(api, db)
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/reply/preview", json={"text": REPLY.format(code=tr.code, departed="__:__")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["code"] == tr.code and body["fields"]["weight"] == {"kg": 72.0}
    assert body["fields"]["kidney_risk"] == "unknown"
    view = api("nurse", "GET", f"cases/transfer/{tr.id}").json()
    assert next(f for f in view["facts"] if f["key"] == "weight")["state"] == "not_known"


def test_only_confirmed_fields_are_saved_as_reported_from_line(api, engine, db):
    seed()
    tr = _referral(api, db)
    dep = _now_hhmm(api)
    text = REPLY.format(code=tr.code, departed=dep)
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/reply",
            json={"text": text, "confirm": ["weight", "egfr"], "departed_confirmed": True})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["saved"]) == ["egfr", "weight"]
    assert r.json()["departed"] == dep
    facts = {f["key"]: f for f in api("nurse", "GET", f"cases/transfer/{tr.id}").json()["facts"]}
    assert facts["weight"]["state"] == "reported" and facts["weight"]["channel"] == "line"
    assert facts["egfr"]["value"] == {"value": 58.0, "test_date": "15 ธ.ค."}
    assert facts["iv_line"]["state"] == "not_known"  # read but not confirmed: not saved
    db.expire_all()
    t = db.get(TransferCase, tr.id)
    assert t.status == "departed" and t.departed_at is not None and t.departed_recorded_at >= t.departed_at


def test_confirming_a_field_that_could_not_be_read_is_refused(api, engine, db):
    seed()
    tr = _referral(api, db)
    blank = api("coordinator.b", "GET", f"transfers/{tr.id}/message").json()["template"]
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/reply", json={"text": blank, "confirm": ["weight"]})
    assert r.status_code == 422


def test_referring_hospital_cannot_record_the_reply(api, engine, db):
    seed()
    tr = _referral(api, db)
    r = api("coordinator.a", "POST", f"transfers/{tr.id}/reply", json={"text": REPLY.format(code=tr.code, departed="__:__"),
                                                                         "confirm": ["weight"]})
    assert r.status_code == 403


def test_thai_text_round_trips_through_reply_and_audit(api, engine, db):
    seed()
    tr = _referral(api, db)
    r = api("coordinator.b", "POST", f"transfers/{tr.id}/reply",
            json={"text": REPLY.format(code=tr.code, departed="__:__"), "confirm": ["iv_line", "outside_imaging"]})
    assert r.status_code == 200, r.text
    facts = {f["key"]: f for f in api("nurse", "GET", f"cases/transfer/{tr.id}").json()["facts"]}
    assert facts["iv_line"]["value"] == {"text": "เบอร์ 20 ตำแหน่ง แขนซ้าย"}
    assert facts["outside_imaging"]["value"] == {"text": "มี เวลา 13:10 (CD)"}
    rows = api("nurse", "GET", f"cases/transfer/{tr.id}/audit").json()["items"]
    assert any("แขนซ้าย" in str(x["detail"]) for x in rows)
    db.expire_all()
    assert db.get(Patient, tr.patient_id).iv_in_situ is True
