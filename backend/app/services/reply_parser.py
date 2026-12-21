"""Read a pasted reply to the referral message by fixed rules: labels on the reply form, Thai or English.

No AI, no guessing: a line still showing its choices ("มี / ไม่มี / ไม่ทราบ") or blanks ("___") is not an answer,
and a number outside a possible range is left blank instead of being clamped. What is read is only a proposal: a
person confirms each field before anything is saved (services.handshake.save_reply).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FACT_KEYS = ("prev_contrast_reaction", "kidney_risk", "egfr", "iv_line", "weight", "outside_imaging")

CODE = re.compile(r"\b(?:TR|ER)-\d{3,}\b")
_TIME = r"([0-9]{1,2}[:.][0-9]{2})"


@dataclass(frozen=True)
class ParsedReply:
    code: str | None
    departed: str | None  # "HH:MM" as written in the reply
    fields: dict[str, object] = field(default_factory=dict)


def _pick(text: str, *patterns: str, flags: int = 0) -> str | None:
    for p in patterns:
        m = re.search(p, text, flags)
        if m:
            return m.group(1).strip()
    return None


def _blank(s: str | None) -> bool:
    return not s or bool(re.search(r"_{2,}", s))


def _tri(s: str | None) -> str | None:
    """yes / no / unknown, only when one answer was given (a line left as 'มี / ไม่มี / ไม่ทราบ' is no answer)."""
    if not s or "/" in s:
        return None
    if re.match(r"^(ไม่มี|no\b)", s, re.I):
        return "no"
    if re.match(r"^(ไม่ทราบ|not known|unknown)", s, re.I):
        return "unknown"
    if re.match(r"^(มี|yes\b)", s, re.I):
        return "yes"
    return None


def _hhmm(s: str | None) -> str | None:
    if not s:
        return None
    h, m = (int(x) for x in re.split(r"[:.]", s))
    return f"{h:02d}:{m:02d}" if h < 24 and m < 60 else None


def _number(s: str | None, lo: float, hi: float) -> float | None:
    if s is None:
        return None
    v = float(s)
    return v if lo < v < hi else None


def parse_reply(text: str) -> ParsedReply:
    t = str(text or "")
    code_m = CODE.search(t)
    departed = _hhmm(_pick(t, r"ออกจาก[^\n:]*:\s*" + _TIME, r"departed[^\n:]*:\s*" + _TIME, flags=re.I))

    prev = _tri(_pick(t, r"สารทึบรังสี\s*:\s*([^\n]+)", r"contrast reaction\s*:\s*([^\n]+)", flags=re.I))
    kidney = _tri(_pick(t, r"ไตวายเฉียบพลัน\s*:\s*([^\n]+)", r"kidney[^\n:]*:\s*([^\n]+)", flags=re.I))

    egfr_v = _number(_pick(t, r"eGFR\s*:\s*([0-9]{1,3}(?:\.[0-9])?)\b", flags=re.I), 0, 200.0001)
    egfr_date = _pick(t, r"วันที่ตรวจ\s*:\s*([^\n]+)", r"test date\s*:\s*([^\n]+)", flags=re.I)
    egfr = {"value": egfr_v, "test_date": None if _blank(egfr_date) else egfr_date[:20]} if egfr_v is not None else None

    iv = _pick(t, r"^\s*IV\s*:\s*([^\n]+)", flags=re.I | re.M)
    iv_line = None if _blank(iv) else {"text": iv[:60]}

    kg = _number(_pick(t, r"น้ำหนัก\s*:\s*([0-9]{1,3}(?:\.[0-9])?)\b", r"weight\s*:\s*([0-9]{1,3}(?:\.[0-9])?)\b", flags=re.I), 0, 400)
    weight = {"kg": kg} if kg is not None else None

    outside_s = _pick(t, r"CT ที่ทำแล้ว\s*:\s*([^\n]+)", r"previous CT\s*:\s*([^\n]+)", flags=re.I)
    if outside_s is None or re.search(r"ไม่มี\s*/\s*มี", outside_s) or "__" in outside_s:
        outside = None
    elif re.match(r"^(ไม่มี|none|no\b)", outside_s, re.I):
        outside = {"none": True}
    else:
        outside = {"text": outside_s[:120]}

    return ParsedReply(
        code=code_m.group(0) if code_m else None,
        departed=departed,
        fields={"prev_contrast_reaction": prev, "kidney_risk": kidney, "egfr": egfr, "iv_line": iv_line,
                "weight": weight, "outside_imaging": outside},
    )
