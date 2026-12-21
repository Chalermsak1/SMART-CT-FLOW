"""Authentication, authorisation, pagination and request helpers."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager

import jwt
from fastapi import Depends, Header, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Conflict, CsrfFailed, Forbidden
from app.core.permissions import Perm, Role, audiences_for, has_perm
from app.core.security import decode_token
from app.database.session import SessionLocal, get_db
from app.models import User
from app.services.audit import audit

bearer = HTTPBearer(auto_error=False, description="JWT from POST /api/v1/auth/login")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_HEADER = "X-CSRF-Token"


def csrf_ok(sent: str | None, expected: object) -> bool:
    return isinstance(expected, str) and bool(expected) and bool(sent) and \
        secrets.compare_digest(sent.encode(), expected.encode())


def get_current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                     db: Session = Depends(get_db)) -> User:
    """A bearer header (scripts, API clients, Swagger) or the browser's HttpOnly session cookie.

    A change made through the cookie must carry the session's CSRF token in ``X-CSRF-Token``: the browser attaches
    the cookie to requests from any page of the same site (other ports on localhost included), but only this
    application's page knows the token.
    """
    via = "bearer"
    if creds is not None and creds.scheme.lower() == "bearer":
        token = creds.credentials
    else:
        via, token = "cookie", request.cookies.get(get_settings().session_cookie_name)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = decode_token(token)
        user = db.get(User, int(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"}) from None
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User inactive or unknown")
    if payload.get("tv", 0) != (user.token_version or 0):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Signed out; sign in again",
                            headers={"WWW-Authenticate": "Bearer"})
    if via == "cookie" and request.method not in SAFE_METHODS and \
            not csrf_ok(request.headers.get(CSRF_HEADER), payload.get("csrf")):
        raise CsrfFailed(f"A change made with the session cookie needs this session's {CSRF_HEADER} header")
    request.state.user = user
    request.state.session_csrf = payload.get("csrf") if via == "cookie" else None
    return user


def require(perm: Perm):  # noqa: ANN201
    def dep(request: Request, user: User = Depends(get_current_user)) -> User:
        if not has_perm(user.role, perm):
            with SessionLocal() as adb:  # denial is audited even though the request fails
                audit(adb, user=user, action="access.denied", entity_type="permission", entity_id=perm.value,
                      detail={"path": request.url.path, "method": request.method}, outcome="denied",
                      ip=request.client.host if request.client else None)
                adb.commit()
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Role '{user.role}' lacks permission '{perm.value}'")
        return user

    return dep


def can_read_clinical(user: User) -> bool:
    return has_perm(user.role, Perm.READ_CLINICAL)


def user_audiences(user: User) -> set[str]:
    return audiences_for(user.role)


def referring_hospital_id(user: User) -> int | None:
    """Return the referring hospital id for any user affiliated with a referring hospital (e.g. Hospital A).

    Under the PDPA minimum-necessary principle, referring-hospital accounts only see their own
    hospital's referrals — never the receiving hospital's CT queue, patients or internal operations.
    """
    if user.hospital is not None and user.hospital.role == "referring":
        return user.hospital.id
    return None


def require_department_staff(user: User) -> None:
    """Block referring-hospital accounts from endpoints that expose the receiving hospital's internal queue."""
    if referring_hospital_id(user) is not None:
        raise Forbidden("Referring-hospital coordinators may only view their own hospital's referrals")


def require_receiving_hospital_staff(user: User, receiving_hospital_id: int | None = None) -> None:
    """Ensure the user belongs to the receiving hospital (never a referring hospital or unaffiliated account)."""
    if user.hospital is None or user.hospital.role != "receiving":
        raise Forbidden("Only receiving-hospital staff may perform this action")
    if receiving_hospital_id is not None and user.hospital.id != receiving_hospital_id:
        raise Forbidden("Only staff of the destination receiving hospital may perform this action")


class PageParams:
    def __init__(self, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        self.limit = limit
        self.offset = offset


def page(items: list, total: int, params: PageParams) -> dict:
    return {"items": items, "total": total, "limit": params.limit, "offset": params.offset}


IdempotencyKey = Header(default=None, alias="Idempotency-Key", max_length=80,
                        description="Optional key making the request safe to retry")


def not_in_clinical_build() -> None:
    """Demo tools (clock and scenario controls, traffic injection): the clinical build refuses them."""
    from app.core.config import get_settings

    if get_settings().clinical_mode:
        raise Conflict("not available in the clinical build: demo tools (clock, scenario and traffic controls) are switched off")


@contextmanager
def ops_write() -> Iterator[None]:
    """Serialise operational writes with the live engine tick."""
    from app.simulation.engine import OPS_LOCK

    with OPS_LOCK:
        yield
