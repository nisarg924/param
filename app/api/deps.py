from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.database import SessionDep
from app.errors import AppError
from app.models import User
from app.services import auth_service

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    session: SessionDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None:
        raise AppError("Please sign in.", 401)
    user = await session.get(User, auth_service.read_access_token(credentials.credentials))
    if user is None or not user.email_verified:
        raise AppError("Please sign in again.", 401)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def client_ip(request: Request) -> str:
    """Real client address behind a proxy requires uvicorn's FORWARDED_ALLOW_IPS."""
    return request.client.host if request.client else "unknown"
