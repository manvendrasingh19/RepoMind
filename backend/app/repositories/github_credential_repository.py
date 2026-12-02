
from datetime import UTC, datetime

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app.core.security import decrypt_token, encrypt_token
from app.models.github_credential import GitHubCredentialModel


class GitHubCredentialRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["github_credentials"]

    async def save(
        self,
        user_id: ObjectId,
        access_token: str,
        scopes: list[str] | None = None,
        token_type: str = "bearer",
    ) -> GitHubCredentialModel:
        """Encrypt and save a user's GitHub access token."""

        if not access_token:
            raise ValueError("GitHub access token cannot be empty.")

        now = datetime.now(UTC)

        document = await self.collection.find_one_and_update(
            {"user_id": user_id},
            {
                "$set": {
                    "encrypted_access_token": encrypt_token(access_token),
                    "scopes": scopes or [],
                    "token_type": token_type,
                    "updated_at": now,
                },
                "$setOnInsert": {
                    "user_id": user_id,
                    "created_at": now,
                },
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

        if document is None:
            raise RuntimeError("Failed to save GitHub credentials.")

        return GitHubCredentialModel.model_validate(document)

    async def get_access_token(
        self,
        user_id: ObjectId,
    ) -> str | None:
        """Retrieve and decrypt a user's GitHub access token."""

        document = await self.collection.find_one(
            {"user_id": user_id},
            {"encrypted_access_token": 1},
        )

        if document is None:
            return None

        return decrypt_token(document["encrypted_access_token"])

    async def delete(self, user_id: ObjectId) -> bool:
        """Delete a user's stored GitHub credentials."""

        result = await self.collection.delete_one(
            {"user_id": user_id}
        )

        return result.deleted_count == 1
