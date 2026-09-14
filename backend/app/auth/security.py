from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Cookie, Depends, Header, HTTPException, Request, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.storage.database import get_session
from app.storage.models import Session, User

SESSION_COOKIE = "legal_session"
CSRF_COOKIE = "legal_csrf"
USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,80}$")
password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
DUMMY_PASSWORD_HASH = password_hasher.hash("Temporisation-Seulement-42!")


def normalize_username(value: str) -> str:
    normalized = value.strip().casefold()
    if not USERNAME_RE.fullmatch(normalized):
        raise ValueError(
            "Le nom d'utilisateur doit contenir 3 à 80 caractères parmi a-z, 0-9, ., _ et -."
        )
    return normalized


def validate_password(password: str) -> None:
    if len(password) < 12:
        raise ValueError("Le mot de passe doit contenir au moins 12 caractères.")
    classes = sum(
        bool(re.search(pattern, password))
        for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]")
    )
    if classes < 3:
        raise ValueError("Le mot de passe doit utiliser au moins trois types de caractères.")


def hash_password(password: str) -> str:
    validate_password(password)
    return password_hasher.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    try:
        return password_hasher.verify(encoded, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def digest_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def aware_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass(slots=True)
class CreatedSession:
    session_token: str
    csrf_token: str
    expires_at: datetime


@dataclass(slots=True)
class AuthContext:
    user: User
    session: Session


async def create_session(
    db: AsyncSession, user: User, settings: Settings | None = None
) -> CreatedSession:
    settings = settings or get_settings()
    session_token = secrets.token_urlsafe(48)
    csrf_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.session_hours)
    db.add(
        Session(
            token_hash=digest_token(session_token),
            user_id=user.id,
            csrf_hash=digest_token(csrf_token),
            expires_at=expires_at,
        )
    )
    await db.commit()
    return CreatedSession(session_token, csrf_token, expires_at)


async def authenticate(
    legal_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    db: AsyncSession = Depends(get_session),
) -> AuthContext:
    if not legal_session:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentification requise"
        )
    row = await db.execute(
        select(Session, User)
        .join(User, User.id == Session.user_id)
        .where(Session.token_hash == digest_token(legal_session), User.active.is_(True))
    )
    result = row.first()
    if not result:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session invalide")
    session, user = result
    if aware_utc(session.expires_at) <= datetime.now(timezone.utc):
        await db.execute(delete(Session).where(Session.token_hash == session.token_hash))
        await db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expirée")
    return AuthContext(user=user, session=session)


async def require_csrf(
    request: Request,
    context: AuthContext = Depends(authenticate),
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> AuthContext:
    cookie_token = request.cookies.get(CSRF_COOKIE)
    if (
        not csrf_header
        or not cookie_token
        or not secrets.compare_digest(csrf_header, cookie_token)
        or not secrets.compare_digest(digest_token(csrf_header), context.session.csrf_hash)
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Jeton CSRF invalide")
    return context


async def require_admin(context: AuthContext = Depends(authenticate)) -> AuthContext:
    if context.user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Droits administrateur requis"
        )
    return context


async def require_admin_csrf(context: AuthContext = Depends(require_csrf)) -> AuthContext:
    if context.user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Droits administrateur requis"
        )
    return context
