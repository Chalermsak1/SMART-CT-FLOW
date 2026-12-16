"""Authentication (JWT) and user administration."""

from __future__ import annotations

import secrets
import time
from collections import defaultdict, deque

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import PageParams, get_current_user, page, require, user_audiences
from app.core.config import get_settings
from app.core.permissions import ROLE_PERMISSIONS, Perm, Role
from app.core.security import (
    create_access_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.database.session import get_db
from app.models import Hospital, User
from app.schemas.requests import LoginRequest, UserCreate, UserUpdate
from app.services.audit import audit

router = APIRouter(tags=["auth"])
_FAILURES: dict[str, deque] = defaultdict(deque)
MAX_FAILURES_PER_MIN = 5


def user_dict(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role,
            "hospital": u.hospital.code if u.hospital else None, "is_active": u.is_active,
            "permissions": sorted(p.value for p in ROLE_PERMISSIONS[Role(u.role)]),
            "audiences": sorted(user_audiences(u))}


def _login(db: Session, request: Request, username: str, password: str, *, response: Response | None = None) -> dict:
    """With ``response`` (a browser sign-in) the token goes into an HttpOnly cookie that page scripts cannot read,
    and the body carries only the session's CSRF token."""
    key = username.lower()
    q = _FAILURES[key]
    now = time.monotonic()
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= MAX_FAILURES_PER_MIN:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts; wait a minute")
    user = db.scalars(select(User).where(User.username == username)).first()
    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        q.append(now)
        audit(db, user=user, action="auth.login_failed", entity_type="user", entity_id=username, outcome="denied",
              ip=request.client.host if request.client else None)
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
    q.clear()
    s = get_settings()
    csrf = secrets.token_urlsafe(32) if response is not None else None
    token = create_access_token(str(user.id), user.role, {"csrf": csrf} if csrf else None)
    audit(db, user=user, action="auth.login", entity_type="user", entity_id=user.id,
          detail={"session": "cookie" if csrf else "token"}, ip=request.client.host if request.client else None)
    db.commit()
    if response is not None:
        # No Max-Age: the cookie ends with the browser session; the JWT inside expires after access_token_minutes.
        response.set_cookie(s.session_cookie_name, token, httponly=True, secure=bool(s.session_cookie_secure),
                            samesite="strict", path="/")
        return {"token_type": "cookie", "csrf_token": csrf, "expires_in": s.access_token_minutes * 60,
                "user": user_dict(user)}
    return {"access_token": token, "token_type": "bearer", "expires_in": s.access_token_minutes * 60,
            "user": user_dict(user)}


@router.post("/auth/login", summary="Log in: a bearer JWT in the body, or (session=cookie) an HttpOnly session cookie")
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    return _login(db, request, body.username, body.password, response=response if body.session == "cookie" else None)


@router.post("/auth/token", summary="OAuth2 password flow (used by the Swagger 'Authorize' button)")
def token(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)) -> dict:
    return _login(db, request, form.username, form.password)


@router.get("/auth/me", summary="The signed-in user; for a cookie session also its CSRF token (for a reloaded page)")
def me(request: Request, user: User = Depends(get_current_user)) -> dict:
    csrf = getattr(request.state, "session_csrf", None)
    return user_dict(user) | ({"csrf_token": csrf} if csrf else {})


@router.post("/auth/logout", status_code=204, summary="End the browser session (clears the session cookie)")
def logout(request: Request, db: Session = Depends(get_db)) -> Response:
    s = get_settings()
    token = request.cookies.get(s.session_cookie_name)
    if token:
        try:
            user = db.get(User, int(decode_token(token)["sub"]))
        except (jwt.PyJWTError, KeyError, ValueError):
            user = None
        if user is not None:
            audit(db, user=user, action="auth.logout", entity_type="user", entity_id=user.id,
                  ip=request.client.host if request.client else None)
            db.commit()
    out = Response(status_code=204)
    out.delete_cookie(s.session_cookie_name, path="/", secure=bool(s.session_cookie_secure), httponly=True,
                      samesite="strict")
    return out


@router.get("/users", tags=["users"])
def list_users(params: PageParams = Depends(), db: Session = Depends(get_db),
               _: User = Depends(require(Perm.READ_AUDIT))) -> dict:
    total = db.scalar(select(func.count()).select_from(User))
    rows = db.scalars(select(User).order_by(User.id).limit(params.limit).offset(params.offset)).all()
    return page([user_dict(u) for u in rows], total, params)


@router.post("/users", tags=["users"], status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db), admin: User = Depends(require(Perm.MANAGE_MACHINES))) -> dict:
    if admin.role != Role.ADMIN:
        raise HTTPException(403, "Only administrators can create users")
    if db.scalars(select(User).where(User.username == body.username)).first():
        raise HTTPException(409, "username already exists")
    h = db.scalars(select(Hospital).where(Hospital.code == body.hospital_code)).first()
    u = User(username=body.username, full_name=body.full_name, role=body.role, password_hash=hash_password(body.password),
             hospital_id=h.id if h else None)
    db.add(u)
    db.flush()
    audit(db, user=admin, action="user.create", entity_type="user", entity_id=u.id, detail={"role": body.role})
    db.commit()
    return user_dict(u)


@router.patch("/users/{user_id}", tags=["users"])
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db),
                admin: User = Depends(require(Perm.MANAGE_MACHINES))) -> dict:
    if admin.role != Role.ADMIN:
        raise HTTPException(403, "Only administrators can modify users")
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "user not found")
    changes = body.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(u, k, v)
    audit(db, user=admin, action="user.update", entity_type="user", entity_id=u.id, detail=changes)
    db.commit()
    return user_dict(u)
