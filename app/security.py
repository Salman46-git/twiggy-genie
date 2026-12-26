from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import ApiToken, User

password_hash = PasswordHash.recommended()


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_token(db: Session, user: User) -> str:
    raw_token = secrets.token_urlsafe(36)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=get_settings().token_ttl_hours)
    db.add(ApiToken(user_id=user.id, token_hash=hash_token(raw_token), expires_at=expires_at))
    db.flush()
    return raw_token


def user_from_token(db: Session, raw_token: str | None) -> User | None:
    if not raw_token or len(raw_token) > 512:
        return None
    token = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(raw_token)))
    if token is None or token.revoked_at is not None:
        return None
    expires = token.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= datetime.now(timezone.utc):
        return None
    return db.get(User, token.user_id)


def authenticate_request(request: Request, db: Session) -> User:
    auth_header = request.headers.get("authorization", "")
    if auth_header:
        kind, _, token = auth_header.partition(" ")
        user = user_from_token(db, token if kind.lower() == "bearer" else None)
    else:
        user = user_from_token(db, request.cookies.get("twiggy_token"))
    if user is None:
        raise HTTPException(status_code=401, detail="Valid authentication is required")
    return user


def require_user(request: Request, db: Session) -> User:
    return authenticate_request(request, db)

