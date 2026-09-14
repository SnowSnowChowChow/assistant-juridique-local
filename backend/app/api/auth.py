from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import (
    CSRF_COOKIE,
    DUMMY_PASSWORD_HASH,
    SESSION_COOKIE,
    AuthContext,
    authenticate,
    aware_utc,
    create_session,
    hash_password,
    normalize_username,
    require_admin,
    require_admin_csrf,
    require_csrf,
    verify_password,
)
from app.config import Settings, get_settings
from app.domain.schemas import AuthView, CreateUserRequest, LoginRequest, SetupRequest, UserView
from app.storage.database import get_session
from app.storage.models import AuditEvent, Session, User

router = APIRouter(prefix="/auth", tags=["authentification"])
users_router = APIRouter(prefix="/users", tags=["utilisateurs"])


def set_auth_cookies(response: Response, session, settings: Settings) -> None:  # type: ignore[no-untyped-def]
    max_age = settings.session_hours * 3600
    response.set_cookie(
        SESSION_COOKIE,
        session.session_token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        session.csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.get("/setup-status")
async def setup_status(db: AsyncSession = Depends(get_session)) -> dict[str, bool]:
    count = await db.scalar(select(func.count(User.id)))
    return {"setup_required": count == 0}


@router.post("/setup", response_model=AuthView, status_code=status.HTTP_201_CREATED)
async def setup_admin(
    payload: SetupRequest,
    response: Response,
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AuthView:
    count = await db.scalar(select(func.count(User.id)))
    if count:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Configuration déjà effectuée"
        )
    try:
        user = User(
            username=normalize_username(payload.username),
            display_name=payload.display_name.strip(),
            password_hash=hash_password(payload.password),
            role="admin",
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    db.add(user)
    await db.flush()
    db.add(
        AuditEvent(actor_id=user.id, action="system.setup", target_type="user", target_id=user.id)
    )
    await db.commit()
    created = await create_session(db, user, settings)
    set_auth_cookies(response, created, settings)
    return AuthView(
        user=UserView.model_validate(user),
        csrf_token=created.csrf_token,
        expires_at=created.expires_at,
    )


@router.post("/login", response_model=AuthView)
async def login(
    payload: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AuthView:
    try:
        username = normalize_username(payload.username)
    except ValueError:
        username = "invalid"
    user = await db.scalar(select(User).where(User.username == username))
    now = datetime.now(timezone.utc)
    if user and user.locked_until and aware_utc(user.locked_until) > now:
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED, detail="Compte temporairement verrouillé"
        )
    password_valid = verify_password(
        payload.password, user.password_hash if user else DUMMY_PASSWORD_HASH
    )
    if not user or not user.active or not password_valid:
        if user:
            user.failed_login_count += 1
            if user.failed_login_count >= 5:
                user.locked_until = now + timedelta(minutes=15)
                user.failed_login_count = 0
            await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Identifiants invalides"
        )
    user.failed_login_count = 0
    user.locked_until = None
    await db.commit()
    created = await create_session(db, user, settings)
    set_auth_cookies(response, created, settings)
    return AuthView(
        user=UserView.model_validate(user),
        csrf_token=created.csrf_token,
        expires_at=created.expires_at,
    )


@router.get("/me", response_model=UserView)
async def me(context: AuthContext = Depends(authenticate)) -> UserView:
    return UserView.model_validate(context.user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    context: AuthContext = Depends(require_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    await db.delete(context.session)
    await db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@users_router.get("", response_model=list[UserView])
async def list_users(
    _context: AuthContext = Depends(require_admin),
    db: AsyncSession = Depends(get_session),
) -> list[UserView]:
    users = (await db.scalars(select(User).order_by(User.username))).all()
    return [UserView.model_validate(user) for user in users]


@users_router.post("", response_model=UserView, status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: CreateUserRequest,
    context: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_session),
) -> UserView:
    try:
        username = normalize_username(payload.username)
        password_hash = hash_password(payload.password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    if await db.scalar(select(User.id).where(User.username == username)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Nom d'utilisateur déjà utilisé"
        )
    user = User(
        username=username,
        display_name=payload.display_name.strip(),
        password_hash=password_hash,
        role=payload.role,
    )
    db.add(user)
    await db.flush()
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="user.create",
            target_type="user",
            target_id=user.id,
            metadata_json=json.dumps({"role": user.role}),
        )
    )
    await db.commit()
    return UserView.model_validate(user)


@users_router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_user(
    user_id: str,
    context: AuthContext = Depends(require_admin_csrf),
    db: AsyncSession = Depends(get_session),
) -> Response:
    if user_id == context.user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Auto-désactivation interdite"
        )
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Utilisateur introuvable")
    user.active = False
    sessions = await db.scalars(select(Session).where(Session.user_id == user.id))
    for item in sessions:
        await db.delete(item)
    db.add(
        AuditEvent(
            actor_id=context.user.id,
            action="user.deactivate",
            target_type="user",
            target_id=user.id,
            metadata_json=json.dumps({}, ensure_ascii=False),
        )
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
