from bson import ObjectId
from pymongo import ASCENDING
from pymongo.asynchronous.database import AsyncDatabase

from app.models.dependency import DependencyModel


class DependencyRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["dependencies"]
        self.repositories = database["repositories"]
        self.symbols = database["symbols"]
        self.files = database["indexed_files"]

    async def _verify_repository_access(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Verify that the repository belongs to the requesting user."""

        repository = await self.repositories.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"_id": 1},
        )

        return repository is not None

    async def _verify_file_access(
        self,
        repository_id: ObjectId,
        file_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Verify repository ownership and file membership."""

        if not await self._verify_repository_access(
            repository_id,
            user_id,
        ):
            return False

        file = await self.files.find_one(
            {
                "_id": file_id,
                "repository_id": repository_id,
            },
            {"_id": 1},
        )

        return file is not None

    async def create(
        self,
        dependency: DependencyModel,
        user_id: ObjectId,
    ) -> DependencyModel:
        """Create a dependency after validating both related symbols."""

        if not await self._verify_repository_access(
            dependency.repository_id,
            user_id,
        ):
            raise PermissionError("Repository access denied.")

        source_symbol = await self.symbols.find_one(
            {
                "_id": dependency.source_symbol_id,
                "repository_id": dependency.repository_id,
                "file_id": dependency.source_file_id,
            },
            {"_id": 1},
        )

        target_symbol = await self.symbols.find_one(
            {
                "_id": dependency.target_symbol_id,
                "repository_id": dependency.repository_id,
                "file_id": dependency.target_file_id,
            },
            {"_id": 1},
        )

        if source_symbol is None or target_symbol is None:
            raise ValueError(
                "Source or target symbol does not exist "
                "in the specified repository and file."
            )

        source_file = await self.files.find_one(
            {
                "_id": dependency.source_file_id,
                "repository_id": dependency.repository_id,
            },
            {"_id": 1},
        )

        target_file = await self.files.find_one(
            {
                "_id": dependency.target_file_id,
                "repository_id": dependency.repository_id,
            },
            {"_id": 1},
        )

        if source_file is None or target_file is None:
            raise ValueError(
                "Source or target file does not exist "
                "in the specified repository."
            )

        document = dependency.model_dump(
            by_alias=True,
            mode="python",
        )

        result = await self.collection.insert_one(document)

        created = await self.collection.find_one(
            {"_id": result.inserted_id}
        )

        if created is None:
            raise RuntimeError("Failed to retrieve the created dependency.")

        return DependencyModel.model_validate(created)

    async def get_by_id(
        self,
        dependency_id: ObjectId,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> DependencyModel | None:
        """Retrieve a dependency from an owned repository."""

        if not await self._verify_repository_access(
            repository_id,
            user_id,
        ):
            return None

        document = await self.collection.find_one(
            {
                "_id": dependency_id,
                "repository_id": repository_id,
            }
        )

        if document is None:
            return None

        return DependencyModel.model_validate(document)

    async def list_by_symbol(
        self,
        repository_id: ObjectId,
        symbol_id: ObjectId,
        user_id: ObjectId,
        direction: str = "both",
        skip: int = 0,
        limit: int = 100,
    ) -> list[DependencyModel]:
        """List incoming, outgoing, or all dependencies of a symbol."""

        if direction not in {"incoming", "outgoing", "both"}:
            raise ValueError(
                "Direction must be incoming, outgoing, or both."
            )

        if skip < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid pagination parameters.")

        if not await self._verify_repository_access(
            repository_id,
            user_id,
        ):
            return []

        symbol = await self.symbols.find_one(
            {
                "_id": symbol_id,
                "repository_id": repository_id,
            },
            {"_id": 1},
        )

        if symbol is None:
            return []

        if direction == "outgoing":
            relationship_filter = {
                "source_symbol_id": symbol_id,
            }
        elif direction == "incoming":
            relationship_filter = {
                "target_symbol_id": symbol_id,
            }
        else:
            relationship_filter = {
                "$or": [
                    {"source_symbol_id": symbol_id},
                    {"target_symbol_id": symbol_id},
                ]
            }

        cursor = (
            self.collection.find(
                {
                    "repository_id": repository_id,
                    **relationship_filter,
                }
            )
            .sort("_id", ASCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            DependencyModel.model_validate(document)
            for document in documents
        ]

    async def list_by_file(
        self,
        repository_id: ObjectId,
        file_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 100,
    ) -> list[DependencyModel]:
        """List dependencies involving a particular file."""

        if skip < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid pagination parameters.")

        if not await self._verify_file_access(
            repository_id,
            file_id,
            user_id,
        ):
            return []

        cursor = (
            self.collection.find(
                {
                    "repository_id": repository_id,
                    "$or": [
                        {"source_file_id": file_id},
                        {"target_file_id": file_id},
                    ],
                }
            )
            .sort("_id", ASCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            DependencyModel.model_validate(document)
            for document in documents
        ]

    async def list_by_repository(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 500,
    ) -> list[DependencyModel]:
        """Retrieve dependencies for an owned repository's architecture graph."""

        if skip < 0 or not 1 <= limit <= 1000:
            raise ValueError("Invalid pagination parameters.")

        if not await self._verify_repository_access(
            repository_id,
            user_id,
        ):
            return []

        cursor = (
            self.collection.find(
                {"repository_id": repository_id}
            )
            .sort("_id", ASCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            DependencyModel.model_validate(document)
            for document in documents
        ]

    async def delete_by_symbol(
        self,
        repository_id: ObjectId,
        symbol_id: ObjectId,
        user_id: ObjectId,
    ) -> int:
        """Delete all incoming and outgoing dependencies of a symbol."""

        if not await self._verify_repository_access(
            repository_id,
            user_id,
        ):
            return 0

        symbol = await self.symbols.find_one(
            {
                "_id": symbol_id,
                "repository_id": repository_id,
            },
            {"_id": 1},
        )

        if symbol is None:
            return 0

        result = await self.collection.delete_many(
            {
                "repository_id": repository_id,
                "$or": [
                    {"source_symbol_id": symbol_id},
                    {"target_symbol_id": symbol_id},
                ],
            }
        )

        return result.deleted_count

    async def delete_by_file(
        self,
        repository_id: ObjectId,
        file_id: ObjectId,
        user_id: ObjectId,
    ) -> int:
        """Delete dependencies involving an owned repository file."""

        if not await self._verify_file_access(
            repository_id,
            file_id,
            user_id,
        ):
            return 0

        result = await self.collection.delete_many(
            {
                "repository_id": repository_id,
                "$or": [
                    {"source_file_id": file_id},
                    {"target_file_id": file_id},
                ],
            }
        )

        return result.deleted_count
