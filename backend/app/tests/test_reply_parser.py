"""The pasted reply is read by fixed rules (no AI). An unfilled form reads as blanks; nothing is guessed."""

from __future__ import annotations

from app.services.handshake import REPLY_TEMPLATE
from app.services.reply_parser import parse_reply

SAMPLE = """TR-006
ออกจาก รพ. เวลา: 14:10
เคยแพ้/มีปฏิกิริยาต่อสารทึบรังสี: ไม่มี
โรคไต / ฟอกไต / ไตวายเฉียบพลัน: ไม่ทราบ
eGFR: 58  วันที่ตรวจ: 15 ธ.ค.
IV: เบอร์ 20 ตำแหน่ง แขนซ้าย
น้ำหนัก: 72 กก.
CT ที่ทำแล้ว: มี เวลา 13:10 (CD)"""


def test_filled_reply_is_read_field_by_field():
    r = parse_reply(SAMPLE)
    assert r.code == "TR-006"
    assert r.departed == "14:10"
    assert r.fields["prev_contrast_reaction"] == "no"
    assert r.fields["kidney_risk"] == "unknown"
    assert r.fields["egfr"] == {"value": 58.0, "test_date": "15 ธ.ค."}
    assert r.fields["iv_line"] == {"text": "เบอร์ 20 ตำแหน่ง แขนซ้าย"}
    assert r.fields["weight"] == {"kg": 72.0}
    assert r.fields["outside_imaging"] == {"text": "มี เวลา 13:10 (CD)"}


def test_blank_template_reads_as_all_blanks():
    r = parse_reply(REPLY_TEMPLATE.format(code="TR-007"))
    assert r.code == "TR-007"
    assert r.departed is None
    assert all(v is None for v in r.fields.values()), r.fields


def test_english_labels_are_read_too():
    r = parse_reply("""ER-014
Departed: 9.05
Contrast reaction: Yes
Kidney disease / dialysis: no
eGFR: 41  Test date: 2026-12-19
IV: 18G right arm
Weight: 95 kg
Previous CT: none""")
    assert r.code == "ER-014"
    assert r.departed == "09:05"
    assert r.fields["prev_contrast_reaction"] == "yes"
    assert r.fields["kidney_risk"] == "no"
    assert r.fields["egfr"] == {"value": 41.0, "test_date": "2026-12-19"}
    assert r.fields["iv_line"] == {"text": "18G right arm"}
    assert r.fields["weight"] == {"kg": 95.0}
    assert r.fields["outside_imaging"] == {"none": True}


def test_a_line_left_as_choices_is_not_an_answer():
    text = SAMPLE.replace("ไม่มี\nโรคไต", "มี / ไม่มี / ไม่ทราบ\nโรคไต")
    assert parse_reply(text).fields["prev_contrast_reaction"] is None


def test_impossible_numbers_are_left_blank_not_clamped():
    text = SAMPLE.replace("eGFR: 58", "eGFR: 580").replace("น้ำหนัก: 72", "น้ำหนัก: 0").replace("14:10", "25:10")
    r = parse_reply(text)
    assert r.fields["egfr"] is None
    assert r.fields["weight"] is None
    assert r.departed is None


def test_no_code_or_garbage_reads_as_nothing():
    r = parse_reply("ok ครับ ส่งแล้ว")
    assert r.code is None and r.departed is None
    assert all(v is None for v in r.fields.values())
    assert parse_reply("").code is None
