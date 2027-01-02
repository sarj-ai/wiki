from __future__ import annotations

from enum import StrEnum
import secrets
import time
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Security, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import APIKeyCookie

from app.auth.dependencies import auth_service_dep, get_current_user, optional_access_token
from app.auth.errors import AuthError
from app.auth.jwt import ACCESS_TOKEN_EXPIRE_MINUTES, REFRESH_TOKEN_EXPIRE_DAYS
from app.auth.schemas import (
    DriveAccess,
    DriveAuthorized,
    PickerProjectNumber,
    PickerRequired,
    UserProfile,
)
from app.auth.service import (
    OAUTH_SCOPES,
    AuthService,
    AuthSession,
)
from app.config import Settings, settings, settings_dep
from app.files.dependencies import files_service_dep
from app.files.service import FilesService
from app.identifiers import FileId, PickerClientId
from app.models.user import User
from app.openapi import authentication_responses


router = APIRouter(prefix="/auth", tags=["auth"])

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"

_is_secure = settings.FRONTEND_URL.scheme == "https"
_SAMESITE: Literal["lax", "strict", "none"] = "lax"

_ACCESS_MAX_AGE = ACCESS_TOKEN_EXPIRE_MINUTES * 60
_REFRESH_MAX_AGE = REFRESH_TOKEN_EXPIRE_DAYS * 86400
_OAUTH_STATE_MAX_AGE = 10 * 60
_OAUTH_STATE_COOKIE_PATH = "/auth/callback"
_refresh_cookie = APIKeyCookie(
    name="refresh_token",
    scheme_name="RefreshCookie",
    auto_error=False,
)


@router.get("/login", include_in_schema=False)
async def login(
    configuration: Annotated[Settings, Depends(settings_dep)],
    *,
    reconnect: bool = False,
) -> RedirectResponse:
    state = secrets.token_urlsafe(32)
    oauth_params: dict[str, str] = {
        "client_id": configuration.GOOGLE_CLIENT_ID,
        "redirect_uri": str(configuration.GOOGLE_REDIRECT_URI),
        "response_type": "code",
        "scope": " ".join(OAUTH_SCOPES),
        "access_type": "offline",
        "include_granted_scopes": "false",
        "state": state,
    }
    if reconnect:
        oauth_params["prompt"] = "consent"
    response = RedirectResponse(url=f"{GOOGLE_AUTH_URL}?{urlencode(oauth_params)}")
    response.delete_cookie(key="oauth_state", path="/")
    response.set_cookie(
        key="oauth_state",
        value=state,
        httponly=True,
        samesite="lax",
        secure=configuration.FRONTEND_URL.scheme == "https",
        max_age=_OAUTH_STATE_MAX_AGE,
        path=_OAUTH_STATE_COOKIE_PATH,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/callback", include_in_schema=False)
async def callback(
    request: Request,
    code: Annotated[str, Query(min_length=1, max_length=4096)],
    state: Annotated[str, Query(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")],
    auth: Annotated[AuthService, Depends(auth_service_dep)],
) -> RedirectResponse:
    expected_state = request.cookies.get("oauth_state")
    try:
        session = await auth.exchange_code_for_session(code, state, expected_state)
    except AuthError as e:
        redirect = _error_redirect(e.redirect_key)
        redirect.delete_cookie(key="oauth_state", path=_OAUTH_STATE_COOKIE_PATH)
        return redirect
    redirect = RedirectResponse(url=settings.frontend_origin, status_code=status.HTTP_302_FOUND)
    set_auth_cookies(redirect, session, domain=settings.COOKIE_DOMAIN)
    redirect.delete_cookie(key="oauth_state", path=_OAUTH_STATE_COOKIE_PATH)
    redirect.headers["Cache-Control"] = "no-store"
    return redirect


@router.post(
    "/logout",
    status_code=status.HTTP_200_OK,
    response_class=JSONResponse,
    operation_id="logout",
    responses={
        200: {
            "description": "Session revoked.",
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {"message": {"type": "string"}},
                        "required": ["message"],
                    }
                }
            },
        }
    },
)
async def logout(
    request: Request,
    auth: Annotated[AuthService, Depends(auth_service_dep)],
    *,
    disconnect: bool = True,
) -> JSONResponse:
    token = request.cookies.get("refresh_token") or optional_access_token(request)
    await auth.revoke_session(token, disconnect=disconnect)
    response = JSONResponse(content={"message": "logged out"})
    clear_auth_cookies(response, domain=settings.COOKIE_DOMAIN)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post(
    "/refresh",
    status_code=status.HTTP_200_OK,
    operation_id="refresh_session",
    response_class=JSONResponse,
    responses=authentication_responses(),
)
async def refresh(
    auth: Annotated[AuthService, Depends(auth_service_dep)],
    refresh_token: Annotated[str | None, Security(_refresh_cookie)],
) -> JSONResponse:
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No refresh token provided",
        )
    try:
        session = await auth.refresh_session(refresh_token)
    except AuthError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(e) or "Token has been revoked",
        ) from e
    response = JSONResponse(content={"message": "refreshed"})
    set_auth_cookies(response, session, domain=settings.COOKIE_DOMAIN)
    response.headers["Cache-Control"] = "no-store"
    return response


class PickerError(StrEnum):
    UNAVAILABLE = "drive_picker_unavailable"


@router.get(
    "/drive-access",
    response_model=DriveAccess,
    status_code=status.HTTP_200_OK,
    operation_id="get_drive_access",
    responses=authentication_responses(),
)
async def get_drive_access(
    file_id: Annotated[FileId, Query(min_length=1, max_length=256, pattern=r"^[a-zA-Z0-9_-]+$")],
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    files: Annotated[FilesService, Depends(files_service_dep)],
    configuration: Annotated[Settings, Depends(settings_dep)],
) -> DriveAccess:
    response.headers["Cache-Control"] = "private, no-store"
    if (
        not current_user.scoped_drive_grant
        or file_id == "root"
        or (await files.get(file_id)).is_app_authorized
    ):
        return DriveAccess(DriveAuthorized(authorized=True))
    key = configuration.DRIVE_PICKER_KEY
    client = configuration.GOOGLE_CLIENT_ID.strip()
    project_number = client.partition("-")[0]
    if (
        key is None
        or not key.get_secret_value()
        or not project_number.isdecimal()
        or not client.endswith(".apps.googleusercontent.com")
    ):
        raise HTTPException(status_code=503, detail=PickerError.UNAVAILABLE)
    return DriveAccess(
        PickerRequired(
            authorized=False,
            app_id=PickerProjectNumber(project_number),
            client_id=PickerClientId(client),
            developer_key=key.get_secret_value(),
            login_hint=current_user.email,
        )
    )


@router.get(
    "/me",
    status_code=status.HTTP_200_OK,
    operation_id="get_current_user",
    responses=authentication_responses(),
)
async def me(current_user: Annotated[User, Depends(get_current_user)]) -> UserProfile:
    return UserProfile.from_user(current_user)


def set_auth_cookies(response: Response, session: AuthSession, *, domain: str | None) -> None:
    if domain is not None:
        response.delete_cookie(
            key="access_token", httponly=True, samesite=_SAMESITE, secure=_is_secure, path="/"
        )
        response.delete_cookie(
            key="refresh_token", httponly=True, samesite=_SAMESITE, secure=_is_secure, path="/"
        )
        response.delete_cookie(
            key="session_exp", httponly=False, samesite=_SAMESITE, secure=_is_secure, path="/"
        )
    response.set_cookie(
        key="access_token",
        value=session.jwt_access,
        max_age=_ACCESS_MAX_AGE,
        httponly=True,
        samesite=_SAMESITE,
        secure=_is_secure,
        path="/",
        domain=domain,
    )
    response.set_cookie(
        key="refresh_token",
        value=session.jwt_refresh,
        max_age=_REFRESH_MAX_AGE,
        httponly=True,
        samesite=_SAMESITE,
        secure=_is_secure,
        path="/",
        domain=domain,
    )
    response.set_cookie(
        key="session_exp",
        value=str(int(time.time() * 1000) + _ACCESS_MAX_AGE * 1000),
        max_age=_REFRESH_MAX_AGE,
        httponly=False,
        samesite=_SAMESITE,
        secure=_is_secure,
        path="/",
        domain=domain,
    )


def clear_auth_cookies(response: Response, *, domain: str | None) -> None:
    domains: list[str | None] = [None]
    if domain is not None:
        domains.append(domain)
    for cookie_domain in domains:
        for key in ("access_token", "refresh_token"):
            response.delete_cookie(
                key=key,
                httponly=True,
                samesite=_SAMESITE,
                secure=_is_secure,
                path="/",
                domain=cookie_domain,
            )
        response.delete_cookie(
            key="session_exp",
            httponly=False,
            samesite=_SAMESITE,
            secure=_is_secure,
            path="/",
            domain=cookie_domain,
        )


def _error_redirect(error_key: str) -> RedirectResponse:
    response = RedirectResponse(
        url=f"{settings.frontend_origin}/login?error={error_key}",
        status_code=status.HTTP_302_FOUND,
    )
    response.headers["Cache-Control"] = "no-store"
    return response
