"""Authentication, authorisation, pagination and request helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import jwt
from fastapi import Depends, Header, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.permissions import Perm, audiences_for, has_perm
from app.core.security import decode_token
from app.database.session import SessionLocal, get_db
from app.models import User
from app.services.audit import audit

bearer = HTTPBearer(auto_error=False, description="JWT from POST /api/v1/auth/login")


def get_current_user(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                     db: Session = Depends(get_db)) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = decode_token(creds.credentials)
        user = db.get(User, int(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"}) from None
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User inactive or unknown")
    request.state.user = user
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


class PageParams:
    def __init__(self, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        self.limit = limit
        self.offset = offset


def page(items: list, total: int, params: PageParams) -> dict:
    return {"items": items, "total": total, "limit": params.limit, "offset": params.offset}


IdempotencyKey = Header(default=None, alias="Idempotency-Key", max_length=80,
                        description="Optional key making the request safe to retry")


@contextmanager
def ops_write() -> Iterator[None]:
    """Serialise operational writes with the live engine tick."""
    from app.simulation.engine import OPS_LOCK

    with OPS_LOCK:
        yield
