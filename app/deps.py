"""Request dependencies: database session and "who is calling" for the API and the web pages."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .models import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token", auto_error=False)


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


DB = Annotated[Session, Depends(get_db)]


def api_user(
    request: Request, db: DB, token: Annotated[str | None, Depends(oauth2_scheme)]
) -> User:
    user_id = request.app.state.tokens.read(token) if token else None
    user = db.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sign in first: POST /api/auth/token, then send the token as a Bearer header.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def api_admin(user: Annotated[User, Depends(api_user)]) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can do this.")
    return user


class LoginRequired(Exception):
    """A page needs a signed-in user; the app turns this into a redirect to /login."""


class AdminRequired(Exception):
    """A cashier tried an admin-only page action; the app answers with a 403 page."""

    def __init__(self, user: User) -> None:
        super().__init__("admin only")
        self.user = user


def web_user(request: Request, db: DB) -> User:
    user_id = request.session.get("uid")
    user = db.get(User, user_id) if isinstance(user_id, int) else None
    if user is None or not user.is_active:
        request.session.clear()
        raise LoginRequired()
    return user


def web_admin(user: Annotated[User, Depends(web_user)]) -> User:
    if not user.is_admin:
        raise AdminRequired(user)
    return user


ApiUser = Annotated[User, Depends(api_user)]
ApiAdmin = Annotated[User, Depends(api_admin)]
WebUser = Annotated[User, Depends(web_user)]
WebAdmin = Annotated[User, Depends(web_admin)]
