"""DICOM identifiers derived deterministically from an exam's accession number.

UIDs use the ``2.25`` root (ISO/IEC 9834-8: a UUID written as an integer), which needs no registered organisation
root. The same accession always yields the same Study Instance UID, so the worklist and the images / MPPS that the
scanner sends back can be matched without storing extra state.
"""

from __future__ import annotations

import uuid

_NAMESPACE = uuid.UUID("65782db6-b754-4e45-aeee-044044216843")  # fixed for Smart CT Flow


def _uid(kind: str, key: str) -> str:
    return f"2.25.{uuid.uuid5(_NAMESPACE, f'{kind}:{key}').int}"


def study_uid(accession: str) -> str:
    return _uid("study", accession)


def sps_id(accession: str) -> str:
    """Scheduled Procedure Step ID (VR SH, at most 16 characters)."""
    return f"S{accession}"[:16]
