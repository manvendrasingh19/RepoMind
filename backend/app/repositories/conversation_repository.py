from datetime import UTC, datetime

from bson import ObjectId
from pymongo import DESCENDING
from pymongo.asynchronous.database import AsyncDatabase

from app.models.conversation import ConversationModel


class ConversationRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["conversations"]
        self.repositories = database["repositories"]
        self.messages = database["messages"]

    async def _verify_repository_access(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Verify that a repository belongs to the requesting user."""

        repository = await self.repositories.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"_id": 1},
        )

        return repository is not None

    async def create(
        self,
        conversation: ConversationModel,
    ) -> ConversationModel:
        """Create a conversation for an owned repository."""

        if not await self._verify_repository_access(
            conversation.repository_id,
            conversation.user_id,
        ):
            raise PermissionError("Repository access denied.")

        document = conversation.model_dump(
            by_alias=True,
            mode="python",
        )

        result = await self.collection.insert_one(document)

        created = await self.collection.find_one(
            {"_id": result.inserted_id}
        )

        if created is None:
            raise RuntimeError("Failed to retrieve the created conversation.")

        return ConversationModel.model_validate(created)

    async def get_by_id(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
    ) -> ConversationModel | None:
        """Retrieve a conversation belonging to a specific user."""

        document = await self.collection.find_one(
            {
                "_id": conversation_id,
                "user_id": user_id,
            }
        )

        if document is None:
            return None

        return ConversationModel.model_validate(document)

    async def list_by_user(
        self,
        user_id: ObjectId,
        repository_id: ObjectId | None = None,
        skip: int = 0,
        limit: int = 20,
    ) -> list[ConversationModel]:
        """List a user's conversations, optionally filtered by repository."""

        if skip < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid pagination parameters.")

        query = {"user_id": user_id}

        if repository_id is not None:
            if not await self._verify_repository_access(
                repository_id,
                user_id,
            ):
                return []

            query["repository_id"] = repository_id

        cursor = (
            self.collection.find(query)
            .sort("updated_at", DESCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            ConversationModel.model_validate(document)
            for document in documents
        ]

    async def update_title(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
        title: str,
    ) -> ConversationModel | None:
        """Update a conversation's title and activity timestamp."""

        normalized_title = title.strip()

        if not normalized_title:
            raise ValueError("Conversation title cannot be empty.")

        await self.collection.update_one(
            {
                "_id": conversation_id,
                "user_id": user_id,
            },
            {
                "$set": {
                    "title": normalized_title,
                    "updated_at": datetime.now(UTC),
                }
            },
        )

        return await self.get_by_id(conversation_id, user_id)

    async def touch(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
    ) -> ConversationModel | None:
        """Update the conversation activity timestamp."""

        await self.collection.update_one(
            {
                "_id": conversation_id,
                "user_id": user_id,
            },
            {
                "$set": {
                    "updated_at": datetime.now(UTC),
                }
            },
        )

        return await self.get_by_id(conversation_id, user_id)

    async def delete(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Delete a conversation and its associated messages."""

        conversation = await self.get_by_id(
            conversation_id,
            user_id,
        )

        if conversation is None:
            return False

        await self.messages.delete_many(
            {"conversation_id": conversation_id}
        )

        result = await self.collection.delete_one(
            {
                "_id": conversation_id,
                "user_id": user_id,
            }
        )

        return result.deleted_count == 1
