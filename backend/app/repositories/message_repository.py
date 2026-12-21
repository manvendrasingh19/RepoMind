from datetime import UTC, datetime

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING
from pymongo.asynchronous.database import AsyncDatabase

from app.models.message import MessageModel


class MessageRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["messages"]
        self.conversations = database["conversations"]

    async def _get_owned_conversation(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
    ) -> dict | None:
        return await self.conversations.find_one(
            {
                "_id": conversation_id,
                "user_id": user_id,
            }
        )

    async def create(
        self,
        message: MessageModel,
        user_id: ObjectId,
    ) -> MessageModel:
        conversation = await self._get_owned_conversation(
            message.conversation_id,
            user_id,
        )

        if conversation is None:
            raise PermissionError(
                "Conversation does not exist or access is denied."
            )

        message_data = message.model_dump(
            by_alias=True,
            mode="python",
        )

        await self.collection.insert_one(message_data)

        await self.conversations.update_one(
            {
                "_id": message.conversation_id,
                "user_id": user_id,
            },
            {
                "$set": {"updated_at": datetime.now(UTC)}
            },
        )

        return MessageModel.model_validate(message_data)

    async def get_by_id(
        self,
        message_id: ObjectId,
        conversation_id: ObjectId,
        user_id: ObjectId,
    ) -> MessageModel | None:
        conversation = await self._get_owned_conversation(
            conversation_id,
            user_id,
        )

        if conversation is None:
            return None

        document = await self.collection.find_one(
            {
                "_id": message_id,
                "conversation_id": conversation_id,
            }
        )

        return (
            MessageModel.model_validate(document)
            if document
            else None
        )

    async def list_by_conversation(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 50,
    ) -> list[MessageModel]:
        if skip < 0:
            raise ValueError("skip cannot be negative.")

        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100.")

        conversation = await self._get_owned_conversation(
            conversation_id,
            user_id,
        )

        if conversation is None:
            return []

        cursor = (
            self.collection.find(
                {"conversation_id": conversation_id}
            )
            .sort("created_at", ASCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            MessageModel.model_validate(document)
            for document in documents
        ]

    async def list_recent_by_conversation(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
        limit: int = 12,
    ) -> list[MessageModel]:
        """Retrieve the latest messages in chronological order."""

        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50.")

        conversation = await self._get_owned_conversation(
            conversation_id,
            user_id,
        )

        if conversation is None:
            return []

        cursor = (
            self.collection.find({"conversation_id": conversation_id})
            .sort("created_at", DESCENDING)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            MessageModel.model_validate(document)
            for document in reversed(documents)
        ]

    async def delete(
        self,
        message_id: ObjectId,
        conversation_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        conversation = await self._get_owned_conversation(
            conversation_id,
            user_id,
        )

        if conversation is None:
            return False

        result = await self.collection.delete_one(
            {
                "_id": message_id,
                "conversation_id": conversation_id,
            }
        )

        if result.deleted_count == 1:
            await self.conversations.update_one(
                {
                    "_id": conversation_id,
                    "user_id": user_id,
                },
                {
                    "$set": {"updated_at": datetime.now(UTC)}
                },
            )
            return True

        return False

    async def delete_by_conversation(
        self,
        conversation_id: ObjectId,
        user_id: ObjectId,
    ) -> int:
        conversation = await self._get_owned_conversation(
            conversation_id,
            user_id,
        )

        if conversation is None:
            return 0

        result = await self.collection.delete_many(
            {"conversation_id": conversation_id}
        )

        return result.deleted_count
