
import secrets
from urllib.parse import urlencode

import httpx
from redis.asyncio import Redis

from app.core.config import settings


class GitHubOAuthError(Exception):
    """Raised when a GitHub OAuth operation fails."""


class GitHubOAuthService:
    AUTHORIZATION_URL = "https://github.com/login/oauth/authorize"
    TOKEN_URL = "https://github.com/login/oauth/access_token"
    API_URL = "https://api.github.com"

    STATE_PREFIX = "oauth:github:state:"

    def __init__(self, redis_client: Redis):
        self.redis = redis_client

    async def create_authorization_url(self) -> tuple[str, str]:
        """Generate an authorization URL and store its state in Redis."""

        state = secrets.token_urlsafe(32)

        stored = await self.redis.set(
            f"{self.STATE_PREFIX}{state}",
            "valid",
            ex=settings.oauth_state_ttl_seconds,
            nx=True,
        )

        if not stored:
            raise GitHubOAuthError("Failed to initialize OAuth state.")

        params = {
            "client_id": settings.github_client_id,
            "redirect_uri": settings.github_callback_url,
            "scope": "repo read:user user:email",
            "state": state,
        }

        authorization_url = (
            f"{self.AUTHORIZATION_URL}?{urlencode(params)}"
        )

        return authorization_url, state

    async def validate_state(self, state: str) -> bool:
        """Validate and consume OAuth state exactly once."""

        if not state:
            return False

        stored = await self.redis.getdel(
            f"{self.STATE_PREFIX}{state}"
        )

        return stored == "valid"

    async def exchange_code(
        self,
        code: str,
    ) -> tuple[str, str, list[str]]:
        """Exchange an authorization code for a GitHub access token."""

        if not code:
            raise GitHubOAuthError("Authorization code is missing.")

        payload = {
            "client_id": settings.github_client_id,
            "client_secret": settings.github_client_secret,
            "code": code,
            "redirect_uri": settings.github_callback_url,
        }

        headers = {
            "Accept": "application/json",
            "User-Agent": settings.app_name,
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    self.TOKEN_URL,
                    data=payload,
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()

        except (httpx.HTTPError, ValueError) as exc:
            raise GitHubOAuthError(
                "Failed to exchange GitHub authorization code."
            ) from exc

        if "error" in data:
            raise GitHubOAuthError(
                "GitHub rejected the authorization request."
            )

        access_token = data.get("access_token")

        if not access_token:
            raise GitHubOAuthError(
                "GitHub did not return an access token."
            )

        token_type = data.get("token_type", "bearer")
        raw_scopes = data.get("scope", "")

        scopes = [
            scope.strip()
            for scope in raw_scopes.replace(",", " ").split()
            if scope.strip()
        ]

        return access_token, token_type, scopes

    async def get_authenticated_user(
        self,
        access_token: str,
    ) -> tuple[dict, list[str]]:
        """Retrieve the authenticated GitHub user's profile and scopes."""

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": settings.app_name,
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"{self.API_URL}/user",
                    headers=headers,
                )
                response.raise_for_status()
                profile = response.json()

        except (httpx.HTTPError, ValueError) as exc:
            raise GitHubOAuthError(
                "Failed to retrieve the GitHub user profile."
            ) from exc

        if not isinstance(profile, dict) or not profile.get("id"):
            raise GitHubOAuthError(
                "GitHub returned an invalid user profile."
            )

        raw_scopes = response.headers.get("X-OAuth-Scopes", "")

        scopes = [
            scope.strip()
            for scope in raw_scopes.split(",")
            if scope.strip()
        ]

        return profile, scopes
