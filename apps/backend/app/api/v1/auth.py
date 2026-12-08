from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import COOKIE, current_user
from app.core.config import get_settings
from app.db.session import get_db
from app.models import User
from app.services import auth

router = APIRouter(prefix="/api/v1/auth")


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


def _set_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(COOKIE, token, max_age=s.session_days * 86400, httponly=True, secure=s.cookie_secure,
                        samesite="lax", path="/")


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    try:
        user = auth.authenticate(db, body.email, body.password, _client(request))
    except auth.Throttled as e:
        raise HTTPException(429, str(e)) from e
    except auth.AuthError as e:
        raise HTTPException(401, str(e)) from e
    _set_cookie(response, auth.create_session(db, user, request.headers.get("user-agent")))
    return auth.view(user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    auth.end_session(db, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")


@router.post("/refresh")
def refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    token = auth.refresh_session(db, request.cookies.get(COOKIE) or "", request.headers.get("user-agent"))
    if token is None:
        raise HTTPException(401, "sign in required")
    _set_cookie(response, token)
    return auth.view(auth.session_user(db, token))


@router.get("/me")
def me(user: User = Depends(current_user)):
    return auth.view(user)


@router.post("/password", status_code=204)
def change_password(body: PasswordIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        auth.change_own_password(db, user, body.current_password, body.new_password)
    except auth.AuthError as e:
        raise HTTPException(422, str(e)) from e
