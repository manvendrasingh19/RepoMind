
import secrets

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.core.config import settings
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthenticationService
from app.services.github_oauth_service import GitHubOAuthError
from app.services.session_service import SessionService

router = APIRouter(prefix="/auth", tags=["Authentication"])

OAUTH_STATE_COOKIE = "repomind_oauth_state"


@router.get("/github/login")
async def github_login(request: Request):
    """Start the GitHub OAuth authorization flow."""

    oauth_service = AuthenticationService(
        request.app.state.mongodb,
        request.app.state.redis,
    ).github_oauth

    authorization_url, state = (
        await oauth_service.create_authorization_url()
    )

    response = RedirectResponse(
        url=authorization_url,
        status_code=302,
    )

    response.set_cookie(
        key=OAUTH_STATE_COOKIE,
        value=state,
        max_age=settings.oauth_state_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )

    return response


@router.get("/github/callback")
async def github_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    """Complete GitHub OAuth authentication."""

    frontend_url = settings.frontend_url

    if error:
        response = RedirectResponse(
            url=f"{frontend_url}/?auth_error=github_denied",
            status_code=302,
        )
        response.delete_cookie(OAUTH_STATE_COOKIE, path="/")
        return response

    if not code or not state:
        response = RedirectResponse(
            url=f"{frontend_url}/?auth_error=invalid_callback",
            status_code=302,
        )
        response.delete_cookie(OAUTH_STATE_COOKIE, path="/")
        return response

    cookie_state = request.cookies.get(OAUTH_STATE_COOKIE)

    if not cookie_state or not secrets.compare_digest(
        cookie_state,
        state,
    ):
        response = RedirectResponse(
            url=f"{frontend_url}/?auth_error=invalid_state",
            status_code=302,
        )
        response.delete_cookie(OAUTH_STATE_COOKIE, path="/")
        return response

    auth_service = AuthenticationService(
        request.app.state.mongodb,
        request.app.state.redis,
    )

    try:
        _, session_token = (
            await auth_service.authenticate_with_github(
                code=code,
                state=state,
            )
        )
    except GitHubOAuthError:
        response = RedirectResponse(
            url=f"{frontend_url}/?auth_error=authentication_failed",
            status_code=302,
        )
        response.delete_cookie(OAUTH_STATE_COOKIE, path="/")
        return response

    response = RedirectResponse(
        url=f"{frontend_url}/",
        status_code=302,
    )

    response.set_cookie(
        key=settings.session_cookie_name,
        value=session_token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )

    response.delete_cookie(OAUTH_STATE_COOKIE, path="/")

    return response


@router.get("/me")
async def get_current_user(request: Request):
    """Retrieve the authenticated user's public profile."""

    session_token = request.cookies.get(
        settings.session_cookie_name
    )

    if not session_token:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    session_service = SessionService(request.app.state.redis)

    user_id = await session_service.get_user_id(session_token)

    if user_id is None:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session.",
        )

    user_repository = UserRepository(request.app.state.mongodb)
    user = await user_repository.get_by_id(user_id)

    if user is None:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=401,
            detail="User account not found.",
        )

    return {
        "id": str(user.id),
        "github_id": user.github_id,
        "username": user.username,
        "email": user.email,
        "avatar_url": user.avatar_url,
    }


@router.post("/logout")
async def logout(request: Request):
    """Invalidate the current browser session."""

    session_token = request.cookies.get(
        settings.session_cookie_name
    )

    if session_token:
        session_service = SessionService(request.app.state.redis)
        await session_service.delete_session(session_token)

    response = RedirectResponse(
        url=f"{settings.frontend_url}/",
        status_code=303,
    )

    response.delete_cookie(
        key=settings.session_cookie_name,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )

    return response
