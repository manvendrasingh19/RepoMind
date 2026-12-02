
from pymongo.asynchronous.database import AsyncDatabase
from redis.asyncio import Redis

from app.models.user import UserModel
from app.repositories.github_credential_repository import (
    GitHubCredentialRepository,
)
from app.repositories.user_repository import UserRepository
from app.services.github_oauth_service import (
    GitHubOAuthError,
    GitHubOAuthService,
)
from app.services.session_service import SessionService


class AuthenticationService:
    def __init__(
        self,
        database: AsyncDatabase,
        redis_client: Redis,
    ):
        self.users = UserRepository(database)
        self.credentials = GitHubCredentialRepository(database)

        self.github_oauth = GitHubOAuthService(redis_client)
        self.sessions = SessionService(redis_client)

    async def authenticate_with_github(
        self,
        code: str,
        state: str,
    ) -> tuple[UserModel, str]:
        """Authenticate a user through GitHub OAuth."""

        # 1. Validate and consume OAuth state.
        valid_state = await self.github_oauth.validate_state(state)

        if not valid_state:
            raise GitHubOAuthError(
                "Invalid or expired OAuth state."
            )

        # 2. Exchange the authorization code.
        access_token, token_type, token_scopes = (
            await self.github_oauth.exchange_code(code)
        )

        # 3. Retrieve the authenticated GitHub profile.
        profile, profile_scopes = (
            await self.github_oauth.get_authenticated_user(
                access_token
            )
        )

        github_id = profile.get("id")
        username = profile.get("login")

        if not isinstance(github_id, int) or not isinstance(username, str):
            raise GitHubOAuthError(
                "GitHub returned an incomplete user profile."
            )

        email = profile.get("email")
        avatar_url = profile.get("avatar_url")

        # 4. Create or update the RepoMind user.
        user = await self.users.get_by_github_id(github_id)

        if user is None:
            user = await self.users.create(
                UserModel(
                    github_id=github_id,
                    username=username,
                    email=email,
                    avatar_url=avatar_url,
                )
            )
        else:
            updates = {
                "username": username,
                "avatar_url": avatar_url,
            }

            # Preserve an existing email if GitHub returns null.
            if email:
                updates["email"] = email

            updated_user = await self.users.update(
                user.id,
                updates,
            )

            if updated_user is None:
                raise RuntimeError(
                    "Failed to update the RepoMind user."
                )

            user = updated_user

        # 5. Encrypt and store the GitHub access token.
        scopes = profile_scopes or token_scopes

        await self.credentials.save(
            user_id=user.id,
            access_token=access_token,
            scopes=scopes,
            token_type=token_type,
        )

        # 6. Create a browser session.
        session_token = await self.sessions.create_session(
            user.id
        )

        return user, session_token
