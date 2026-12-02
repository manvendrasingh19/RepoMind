
import hashlib
import secrets

from bson import ObjectId
from redis.asyncio import Redis

from app.core.config import settings


class SessionService:
    SESSION_PREFIX = "session:"

    def __init__(self, redis_client: Redis):
        self.redis = redis_client

    @classmethod
    def _get_session_key(cls, session_token: str) -> str:
        """Hash the session token before using it as a Redis key."""
        token_hash = hashlib.sha256(
            session_token.encode("utf-8")
        ).hexdigest()

        return f"{cls.SESSION_PREFIX}{token_hash}"

    async def create_session(self, user_id: ObjectId) -> str:
        """Create a secure session and return its browser token."""
        session_token = secrets.token_urlsafe(32)
        session_key = self._get_session_key(session_token)

        stored = await self.redis.set(
            session_key,
            str(user_id),
            ex=settings.session_ttl_seconds,
            nx=True,
        )

        if not stored:
            raise RuntimeError("Failed to create authentication session.")

        return session_token

    async def get_user_id(
        self,
        session_token: str,
    ) -> ObjectId | None:
        """Resolve a browser session to its MongoDB user ID."""
        if not session_token:
            return None

        session_key = self._get_session_key(session_token)
        user_id = await self.redis.get(session_key)

        if user_id is None:
            return None

        try:
            return ObjectId(user_id)
        except (TypeError, ValueError):
            await self.redis.delete(session_key)
            return None

    async def delete_session(self, session_token: str) -> bool:
        """Invalidate a browser session."""
        if not session_token:
            return False

        session_key = self._get_session_key(session_token)

        return bool(await self.redis.delete(session_key))
