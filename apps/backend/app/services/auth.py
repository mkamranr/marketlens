"""Local accounts: argon2id password hashes, server-side sessions, login rate limiting and user management.

The session cookie carries a random token; the database stores only its SHA-256, so a leaked database does not
yield usable sessions. Every user-management change is audit-logged.
"""

import hashlib
import logging
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import ROLES, User, UserSession
from app.services.llm_config import audit

log = logging.getLogger(__name__)
_hasher = PasswordHasher()
_DUMMY_HASH = _hasher.hash("timing-equalizer")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 10
RANK = {r: i for i, r in enumerate(reversed(ROLES))}  # readonly 0 < standard 1 < analyst 2 < admin 3

# Login throttling (per email and per client address): MAX_FAILURES within WINDOW locks for WINDOW.
MAX_FAILURES, WINDOW = 5, 15 * 60
_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()


class AuthError(ValueError):
    pass


class Throttled(AuthError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"password must be at least {MIN_PASSWORD} characters")
    return _hasher.hash(password)


def at_least(role: str, minimum: str) -> bool:
    return RANK.get(role, -1) >= RANK[minimum]


# ---------------------------------------------------------------- login

def _recent_failures(key: str, now: float) -> list[float]:
    times = [t for t in _failures.get(key, []) if now - t < WINDOW]
    _failures[key] = times
    return times


def authenticate(db: Session, email: str, password: str, client: str) -> User:
    email = email.strip().lower()
    keys = (f"email:{email}", f"client:{client}")
    now = time.monotonic()
    with _failures_lock:
        if any(len(_recent_failures(k, now)) >= MAX_FAILURES for k in keys):
            raise Throttled("too many failed sign-in attempts; try again in 15 minutes")
    user = db.scalar(select(User).where(User.email == email))
    try:
        _hasher.verify(user.password_hash if user else _DUMMY_HASH, password)  # same cost for unknown emails
        ok = user is not None and user.active
    except VerificationError:
        ok = False
    if not ok:
        with _failures_lock:
            for k in keys:
                _failures.setdefault(k, []).append(now)
        log.info("sign-in failed", extra={"extra_fields": {"client": client}})
        raise AuthError("invalid email or password")
    with _failures_lock:
        for k in keys:
            _failures.pop(k, None)
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(password)
    user.last_login_at = _now()
    db.commit()
    return user


def create_session(db: Session, user: User, user_agent: str | None) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    db.add(UserSession(id=_digest(token), user_id=user.id, created_at=now, last_seen_at=now,
                       expires_at=now + timedelta(days=get_settings().session_days), user_agent=(user_agent or "")[:300]))
    db.execute(delete(UserSession).where(UserSession.expires_at < now))  # housekeeping
    db.commit()
    return token


def session_user(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    s = db.get(UserSession, _digest(token))
    if s is None or s.expires_at <= _now():
        return None
    user = db.get(User, s.user_id)
    if user is None or not user.active:
        return None
    if _now() - s.last_seen_at > timedelta(minutes=5):
        s.last_seen_at = _now()
        db.commit()
    return user


def refresh_session(db: Session, token: str, user_agent: str | None) -> str | None:
    """Rotate the token and extend the session; the old token stops working."""
    user = session_user(db, token)
    if user is None:
        return None
    db.execute(delete(UserSession).where(UserSession.id == _digest(token)))
    return create_session(db, user, user_agent)


def end_session(db: Session, token: str | None) -> None:
    if token:
        db.execute(delete(UserSession).where(UserSession.id == _digest(token)))
        db.commit()


# ---------------------------------------------------------------- user management

def view(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role, "active": u.active,
            "must_change_password": u.must_change_password, "created_at": u.created_at, "last_login_at": u.last_login_at}


def _check_role(role: str) -> None:
    if role not in ROLES:
        raise AuthError(f"role must be one of {ROLES}")


def create_user(db: Session, email: str, name: str, role: str, password: str, actor: str,
                must_change_password: bool = True) -> User:
    email = email.strip().lower()
    if not EMAIL.match(email):
        raise AuthError("invalid email address")
    _check_role(role)
    if db.scalar(select(User.id).where(User.email == email)):
        raise AuthError("a user with this email already exists")
    user = User(email=email, name=name.strip() or email, role=role, password_hash=hash_password(password),
                must_change_password=must_change_password)
    db.add(user)
    db.flush()
    audit(db, actor, "create", "user", user.id, {"email": email, "role": role})
    db.commit()
    return user


def _active_admins(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True)))


def update_user(db: Session, user_id: str, data: dict, actor: str) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise LookupError("user not found")
    removing_admin = user.role == "admin" and user.active and (
        data.get("role", "admin") != "admin" or data.get("active") is False)
    if removing_admin and _active_admins(db) <= 1:
        raise AuthError("cannot remove the last active administrator")
    changed = {}
    if "role" in data:
        _check_role(data["role"])
        user.role = changed["role"] = data["role"]
    if "name" in data:
        user.name = changed["name"] = data["name"].strip() or user.name
    if "active" in data:
        user.active = changed["active"] = bool(data["active"])
    if data.get("password"):
        user.password_hash = hash_password(data["password"])
        user.must_change_password = True
        changed["password"] = "reset"
    if changed.get("active") is False or "password" in changed or "role" in changed:
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))  # sign out everywhere
    audit(db, actor, "update", "user", user.id, changed)
    db.commit()
    return user


def change_own_password(db: Session, user: User, current: str, new: str) -> None:
    try:
        _hasher.verify(user.password_hash, current)
    except VerificationError as e:
        raise AuthError("current password is incorrect") from e
    user.password_hash = hash_password(new)
    user.must_change_password = False
    audit(db, f"user:{user.id}", "change_password", "user", user.id)
    db.commit()


def bootstrap_admin(db: Session) -> None:
    """Create the first administrator from INITIAL_ADMIN_EMAIL / INITIAL_ADMIN_PASSWORD when no user exists."""
    s = get_settings()
    if db.scalar(select(User.id).limit(1)):
        return
    if not (s.initial_admin_email and s.initial_admin_password):
        log.warning("no users exist: set INITIAL_ADMIN_EMAIL and INITIAL_ADMIN_PASSWORD to create the first admin")
        return
    create_user(db, s.initial_admin_email, "Administrator", "admin", s.initial_admin_password, "system",
                must_change_password=False)
    log.info("initial administrator created", extra={"extra_fields": {"email": s.initial_admin_email.lower()}})
