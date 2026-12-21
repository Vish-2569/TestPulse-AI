import logging
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Request, Response

from app.auth import (
    DISABLED,
    INVALID,
    SESSION_COOKIE,
    admin_enabled,
    create_session,
    read_session,
    verify_password,
)
from app.config import get_settings
from app.net import client_ip
from app.schemas import AuthStateOut

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger(__name__)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _cookie_attributes(secure: bool) -> dict:
    return {"httponly": True, "samesite": "strict", "secure": secure, "path": "/"}


@router.post("/login", response_model=AuthStateOut)
def login(
    request: Request,
    response: Response,
    # Embedded so the body is {"password": "..."}; validation errors never echo it (see main).
    password: Annotated[str, Body(embed=True)],
) -> dict:
    settings = get_settings()
    if not admin_enabled(settings):
        raise HTTPException(status_code=403, detail=DISABLED)
    if not settings.COOKIE_SECURE and request.url.hostname not in LOCAL_HOSTS:
        raise HTTPException(
            status_code=403, detail="COOKIE_SECURE=false is only allowed on localhost"
        )
    if not verify_password(settings, password):
        # The attempt is logged without the password; the reply never says which part was wrong.
        logger.warning(
            "Failed admin sign-in from %s", client_ip(request.scope, settings.TRUSTED_PROXIES)
        )
        raise HTTPException(status_code=401, detail=INVALID)
    token, session = create_session(settings)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(settings.SESSION_MAX_AGE_HOURS * 3600),
        expires=session.expires_at,
        **_cookie_attributes(settings.COOKIE_SECURE),
    )
    logger.info("Admin signed in from %s", client_ip(request.scope, settings.TRUSTED_PROXIES))
    return {"authenticated": True, "expires_at": session.expires_at, "admin_enabled": True}


@router.post("/logout", response_model=AuthStateOut)
def logout(response: Response) -> dict:
    settings = get_settings()
    response.delete_cookie(SESSION_COOKIE, **_cookie_attributes(settings.COOKIE_SECURE))
    return {"authenticated": False, "expires_at": None, "admin_enabled": admin_enabled(settings)}


@router.get("/me", response_model=AuthStateOut)
def me(request: Request) -> dict:
    settings = get_settings()
    session = read_session(settings, request.cookies.get(SESSION_COOKIE))
    return {
        "authenticated": session is not None,
        "expires_at": session.expires_at if session else None,
        "admin_enabled": admin_enabled(settings),
    }
