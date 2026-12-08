"""Authentication and role checks shared by all routers."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import User
from app.services import auth

COOKIE = "ml_session"


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user = auth.session_user(db, request.cookies.get(COOKIE))
    if user is None:
        raise HTTPException(401, "sign in required")
    return user


def require(minimum: str):
    """Dependency: signed-in user with at least the given role (readonly < standard < analyst < admin)."""

    def check(user: User = Depends(current_user)) -> User:
        if not auth.at_least(user.role, minimum):
            raise HTTPException(403, f"requires the {minimum} role or higher")
        return user

    return check
