"""The referral message: what the CT team needs from the referring hospital, and the reply form it is answered on.

The message is copied by a person into the channel the hospitals already use (LINE group, phone, fax); no messaging
API is assumed. It names the patient only by the referral code.
"""

from __future__ import annotations

import math
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.errors import Conflict, ValidationFailed
from app.core.timeutil import clock, to_local_iso
from app.models import Hospital, TransferCase, User
from app.services import department as D
from app.services import readiness_facts as R
from app.services.audit import audit
from app.services.clock import SimNow
from app.services.events import log_event
from app.services.reply_parser import FACT_KEYS, ParsedReply, parse_reply

# ------------------------------------------------------------------------------------- the message
# The reply form: the code on the first line, one fact per line, choices to keep or delete. Read by reply_parser.
REPLY_TEMPLATE = """{code}
ออกจาก รพ. เวลา: __:__
เคยแพ้/มีปฏิกิริยาต่อสารทึบรังสี: มี / ไม่มี / ไม่ทราบ
โรคไต / ฟอกไต / ไตวายเฉียบพลัน: มี / ไม่มี / ไม่ทราบ
eGFR: ___  วันที่ตรวจ: ___
IV: เบอร์ ___ ตำแหน่ง ___
น้ำหนัก: ___ กก.
CT ที่ทำแล้ว: ไม่มี / มี เวลา __:__ (CD / Imaging Hub)"""


PROTOCOL_TH = {"brain": "CT สมอง", "chest": "CT ทรวงอก", "abdomen": "CT ช่องท้อง", "cta": "CTA หลอดเลือด"}


def outbound_message(db: Session, tr: TransferCase) -> str:
    """The Thai message for the referring hospital, built from the department's rules for this pathway."""
    receiving = db.get(Hospital, tr.receiving_hospital_id)
    hosp = receiving.name if receiving else "โรงพยาบาลปลายทาง"
    rule = D.readiness_rule(db, f"referral_{tr.urgency}")
    exam = tr.exam
    contrast = bool(exam and exam.contrast)
    scan = PROTOCOL_TH.get(exam.protocol_code, exam.protocol_code) if exam else "CT"
    lines = [f"[{hosp} · CT] รับผู้ป่วยแล้ว  {tr.code} · {scan}{' (ฉีดสารทึบรังสี)' if contrast else ''}"]
    if contrast:
        lines.append("• ข้อมูลที่ CT ต้องใช้: ประวัติแพ้/ปฏิกิริยาต่อสารทึบรังสี, โรคไต/ฟอกไต")
        if rule["await_egfr"]:
            lines.append("• ผล eGFR ล่าสุดพร้อมวันที่ตรวจ (ถ้ามี)")
        else:
            lines.append(f"• ไม่ต้องรอผล eGFR ก่อนส่ง (แนวทางของ {hosp})")
        iv_text = D.get(db).iv_request_text
        if iv_text:
            lines.append(f"• ขอเปิด IV: {iv_text}")
    lines += ["• ถ้าทำ CT แล้ว ส่ง CD มากับผู้ป่วย", "ตอบกลับตามแบบฟอร์มด้านล่าง ไม่ต้องถ่ายรูปใบส่งตัว", "",
              REPLY_TEMPLATE.format(code=tr.code)]
    return "\n".join(lines)


def mark_sent(db: Session, *, tr: TransferCase, channel: str, happened_at: datetime, user: User, now: SimNow) -> None:
    audit(db, user=user, action="referral.message_sent", entity_type="transfer", entity_id=tr.id,
          detail={"channel": channel, "happened_at": to_local_iso(happened_at), "recorded_at": to_local_iso(now.utc)})
    log_event(db, day=now.day, sim_at=happened_at, recorded_at=now.utc, kind="transfer.message_sent",
              category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code}: message with what CT needs sent by {channel}")


def preview_reply(tr: TransferCase, text: str) -> ParsedReply:
    """Read the reply without saving anything; refuse a reply that names another patient or no patient."""
    if not text or not text.strip():
        raise ValidationFailed("nothing pasted")
    if len(text) > 4000:
        raise ValidationFailed("the reply is too long for the reply form (4000 characters at most)")
    parsed = parse_reply(text)
    if parsed.code is None:
        raise ValidationFailed(f"the reply must start with the referral code {tr.code}; nothing was saved")
    if parsed.code != tr.code:
        raise Conflict(f"this reply is for {parsed.code}, not {tr.code}; check you picked the right patient. Nothing was saved")
    return parsed


def already_checked(db: Session, tr: TransferCase) -> list[str]:
    """Items already compared with the original (checked, or found to differ): a reply can no longer change them."""
    facts = R.facts_for(db, tr.patient_id)
    return [k for k in FACT_KEYS if k in facts and facts[k].status in ("checked", "differs")]


def _latest_minute_at_or_before(hhmm: str, now_minute: float) -> float:
    """A time of day ("00:12") as the latest such minute of the service day at or before now: the clock counts on
    past midnight (00:12 after 23:59 is minute 1452), so a time of day alone does not say which day it was."""
    h, m = (int(x) for x in hhmm.split(":"))
    minute = h * 60 + m
    return minute + 1440 * math.floor((now_minute + 1e-6 - minute) / 1440)


def save_reply(db: Session, *, tr: TransferCase, text: str, confirm: list[str], departed_confirmed: bool, user: User,
               now: SimNow) -> dict:
    """Save only what a person confirmed, as reported by LINE (reply time = now). Re-reads the text server-side."""
    from app.services import transfers as T

    parsed = preview_reply(tr, text)
    unknown = [k for k in confirm if k not in FACT_KEYS]
    if unknown:
        raise ValidationFailed(f"unknown items: {', '.join(unknown)}")
    empty = [k for k in confirm if parsed.fields.get(k) is None]
    if empty:
        raise ValidationFailed(f"could not read {', '.join(empty)} from the reply; untick it or add it by hand")
    departed_minute = None
    if departed_confirmed:
        if parsed.departed is None:
            raise ValidationFailed("no departure time could be read; untick it or record the departure by hand")
        departed_minute = _latest_minute_at_or_before(parsed.departed, now.minute)
        accepted = now.minutes(tr.accepted_at)
        if accepted is not None and departed_minute < accepted - 1e-6:
            raise ValidationFailed(f"departure {parsed.departed} is before the referral was accepted "
                                   f"({clock(accepted)}); check the time in the reply, or untick it")
    rule = D.readiness_rule(db, f"referral_{tr.urgency}")
    saved = []
    for k in FACT_KEYS:
        if k in confirm:
            R.report(db, code=tr.code, patient=tr.patient, exam=tr.exam, key=k, value=parsed.fields[k], channel="line",
                     note="pasted reply", happened_at=now.utc, rule=rule, user=user, now=now)
            saved.append(k)
    departed = None
    if departed_minute is not None and tr.status in ("accepted", "patient_ready"):
        T.depart(db, tr=tr, user=user, now=now, happened_at_minute=departed_minute, note="from pasted reply")
        departed = parsed.departed
    audit(db, user=user, action="referral.reply_recorded", entity_type="transfer", entity_id=tr.id,
          detail={"saved": saved, "departed": departed, "channel": "line", "recorded_at": to_local_iso(now.utc)})
    log_event(db, day=now.day, sim_at=now.utc, kind="transfer.reply_recorded", category="transfer", exam_id=tr.exam_id,
              message=f"{tr.code}: reply from the referring hospital recorded ({len(saved)} items confirmed)")
    return {"saved": saved, "departed": departed}
