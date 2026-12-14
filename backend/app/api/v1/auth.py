"""Authentication (JWT) and user administration."""

from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import PageParams, get_current_user, page, require, user_audiences
from app.core.config import get_settings
from app.core.permissions import ROLE_PERMISSIONS, Perm, Role
from app.core.security import create_access_token, hash_password, verify_password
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


def _login(db: Session, request: Request, username: str, password: str) -> dict:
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
    token = create_access_token(str(user.id), user.role)
    audit(db, user=user, action="auth.login", entity_type="user", entity_id=user.id,
          ip=request.client.host if request.client else None)
    db.commit()
    return {"access_token": token, "token_type": "bearer", "expires_in": get_settings().access_token_minutes * 60,
            "user": user_dict(user)}


@router.post("/auth/login", summary="Log in with username/password (JSON) and receive a JWT")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    return _login(db, request, body.username, body.password)


@router.post("/auth/token", summary="OAuth2 password flow (used by the Swagger 'Authorize' button)")
def token(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)) -> dict:
    return _login(db, request, form.username, form.password)


@router.get("/auth/me")
def me(user: User = Depends(get_current_user)) -> dict:
    return user_dict(user)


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
