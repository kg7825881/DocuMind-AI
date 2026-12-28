"""Signing in and out, and one-time links."""

from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Header, Request, Response

from documind.api.dependencies import Member, Sessions, client_ip, require_same_origin
from documind.api.schemas import AcceptLinkRequest, AccessToken, LoginRequest
from documind.core.settings import ApiSettings
from documind.modules import audit
from documind.modules.identity import accounts
from documind.modules.identity.sessions import SessionTokens, revoke_sessions

COOKIE = "documind_refresh"

router = APIRouter(
    prefix="/auth", tags=["authentication"], dependencies=[Depends(require_same_origin)]
)
RefreshCookie = Annotated[str | None, Cookie(alias=COOKIE, include_in_schema=False)]


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
    user_agent: Annotated[str | None, Header(include_in_schema=False)] = None,
) -> AccessToken:
    tokens = await sessions.login(
        body.email,
        body.password.get_secret_value(),
        ip=client_ip(request),
        user_agent=user_agent,
    )
    return _deliver(tokens, request, response)


@router.post("/refresh")
async def refresh(
    request: Request, response: Response, sessions: Sessions, cookie: RefreshCookie = None
) -> AccessToken:
    return _deliver(await sessions.refresh(cookie, ip=client_ip(request)), request, response)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, sessions: Sessions, cookie: RefreshCookie = None
) -> None:
    await sessions.logout(cookie)
    _clear_cookie(request, response)


@router.post("/logout-all", status_code=204)
async def logout_all(caller: Member, request: Request, response: Response) -> None:
    await revoke_sessions(caller.db, caller.principal.user_id)
    audit.record(caller.db, caller.actor, "session.all_ended")
    _clear_cookie(request, response)


@router.post("/invites/accept", status_code=204)
async def accept_link(body: AcceptLinkRequest, request: Request) -> None:
    """Join with an invite, or set a new password with a reset link. Then log in."""
    await accounts.accept_link(
        request.app.state.database,
        body.token,
        body.password.get_secret_value(),
        body.display_name,
        ip=client_ip(request),
    )


def _deliver(tokens: SessionTokens, request: Request, response: Response) -> AccessToken:
    settings: ApiSettings = request.app.state.settings
    if tokens.refresh_token is not None:
        response.set_cookie(
            COOKIE,
            tokens.refresh_token,
            max_age=settings.session_idle_days * 24 * 60 * 60,
            path=_cookie_path(request),
            httponly=True,
            secure=True,
            samesite="strict",
        )
    return AccessToken(
        access_token=tokens.access_token, expires_in=settings.access_token_minutes * 60
    )


def _clear_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(
        COOKIE, path=_cookie_path(request), httponly=True, secure=True, samesite="strict"
    )


def _cookie_path(request: Request) -> str:
    # Sent only to these endpoints, never with ordinary API calls.
    return request.url.path[: request.url.path.index("/auth/") + len("/auth")]
