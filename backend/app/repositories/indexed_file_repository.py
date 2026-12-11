from datetime import UTC, datetime

from bson import ObjectId
from pymongo import ASCENDING, ReturnDocument, UpdateOne
from pymongo.asynchronous.database import AsyncDatabase

from app.models.indexed_file import IndexedFileModel, ParsingStatus


class IndexedFileRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["indexed_files"]
        self.repositories = database["repositories"]

    async def _verify_ownership(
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
        indexed_file: IndexedFileModel,
        user_id: ObjectId,
    ) -> IndexedFileModel:
        """Create an indexed file after verifying repository ownership."""

        if not await self._verify_ownership(
            indexed_file.repository_id,
            user_id,
        ):
            raise PermissionError("Repository access denied.")

        document = indexed_file.model_dump(
            by_alias=True,
            mode="python",
        )

        result = await self.collection.insert_one(document)

        created = await self.collection.find_one(
            {"_id": result.inserted_id}
        )

        if created is None:
            raise RuntimeError("Failed to retrieve the indexed file.")

        return IndexedFileModel.model_validate(created)


    async def upsert_by_path(
        self,
        indexed_file: IndexedFileModel,
        user_id: ObjectId,
    ) -> IndexedFileModel:
        """Insert or update a file while preserving unchanged parse state."""

        if not await self._verify_ownership(
            indexed_file.repository_id,
            user_id,
        ):
            raise PermissionError("Repository access denied.")

        now = datetime.now(UTC)

        content_unchanged = {
            "$eq": [
                "$content_hash",
                {"$literal": indexed_file.content_hash},
            ]
        }

        document = await self.collection.find_one_and_update(
            {
                "repository_id": indexed_file.repository_id,
                "path": indexed_file.path,
            },
            [
                {
                    "$set": {
                        "repository_id": {
                            "$literal": indexed_file.repository_id,
                        },
                        "path": {
                            "$literal": indexed_file.path,
                        },
                        "language": {
                            "$literal": indexed_file.language,
                        },
                        "blob_sha": {
                            "$literal": indexed_file.blob_sha,
                        },
                        "content_hash": {
                            "$literal": indexed_file.content_hash,
                        },
                        "size": {
                            "$literal": indexed_file.size,
                        },
                        "parsing_status": {
                            "$cond": [
                                content_unchanged,
                                {
                                    "$ifNull": [
                                        "$parsing_status",
                                        ParsingStatus.PENDING.value,
                                    ]
                                },
                                ParsingStatus.PENDING.value,
                            ]
                        },
                        "indexed_at": {
                            "$cond": [
                                content_unchanged,
                                {
                                    "$ifNull": [
                                        "$indexed_at",
                                        {"$literal": now},
                                    ]
                                },
                                {"$literal": now},
                            ]
                        },
                    }
                }
            ],
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

        if document is None:
            raise RuntimeError(
                "Failed to retrieve the upserted indexed file."
            )

        return IndexedFileModel.model_validate(document)

    async def upsert_many_by_path(
        self,
        repository_id: ObjectId,
        indexed_files: list[IndexedFileModel],
        user_id: ObjectId,
        scan_id: ObjectId,
    ) -> dict[str, int]:
        """Bulk upsert files while preserving unchanged parsing state."""

        if not await self._verify_ownership(
            repository_id,
            user_id,
        ):
            raise PermissionError("Repository access denied.")

        if any(
            indexed_file.repository_id != repository_id
            for indexed_file in indexed_files
        ):
            raise ValueError(
                "All indexed files must belong to the specified repository."
            )

        paths = [indexed_file.path for indexed_file in indexed_files]

        if len(paths) != len(set(paths)):
            raise ValueError(
                "Duplicate file paths found in the bulk operation."
            )

        if not indexed_files:
            return {
                "submitted": 0,
                "matched": 0,
                "modified": 0,
                "upserted": 0,
            }

        now = datetime.now(UTC)
        operations = []

        for indexed_file in indexed_files:
            content_unchanged = {
                "$eq": [
                    "$content_hash",
                    {"$literal": indexed_file.content_hash},
                ]
            }

            update_pipeline = [
                {
                    "$set": {
                        "repository_id": {
                            "$literal": repository_id,
                        },
                        "path": {
                            "$literal": indexed_file.path,
                        },
                        "language": {
                            "$literal": indexed_file.language,
                        },
                        "blob_sha": {
                            "$literal": indexed_file.blob_sha,
                        },
                        "content_hash": {
                            "$literal": indexed_file.content_hash,
                        },
                        "size": {
                            "$literal": indexed_file.size,
                        },
                        "last_seen_scan_id": {
                            "$literal": scan_id,
                        },
                        "parsing_status": {
                            "$cond": [
                                content_unchanged,
                                {
                                    "$ifNull": [
                                        "$parsing_status",
                                        ParsingStatus.PENDING.value,
                                    ]
                                },
                                ParsingStatus.PENDING.value,
                            ]
                        },
                        "indexed_at": {
                            "$cond": [
                                content_unchanged,
                                {
                                    "$ifNull": [
                                        "$indexed_at",
                                        {"$literal": now},
                                    ]
                                },
                                {"$literal": now},
                            ]
                        },
                    }
                }
            ]

            operations.append(
                UpdateOne(
                    {
                        "repository_id": repository_id,
                        "path": indexed_file.path,
                    },
                    update_pipeline,
                    upsert=True,
                )
            )

        result = await self.collection.bulk_write(
            operations,
            ordered=False,
        )

        return {
            "submitted": len(operations),
            "matched": result.matched_count,
            "modified": result.modified_count,
            "upserted": result.upserted_count,
        }


    async def delete_not_seen_in_scan(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        scan_id: ObjectId,
        job_id: ObjectId,
        lock_id: str,
    ) -> int:
        """Delete stale files after verifying the active indexing lease."""

        if not lock_id:
            raise ValueError("Lock ID cannot be empty.")

        now = datetime.now(UTC)

        # Verify that this worker still owns an active repository lease.
        active_lease = await self.repositories.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
                "indexing_lock_id": lock_id,
                "indexing_lock_job_id": job_id,
                "indexing_lock_expires_at": {"$gt": now},
            },
            {"_id": 1},
        )

        if active_lease is None:
            raise RuntimeError(
                "Cannot reconcile files without an active indexing lease."
            )

        # Records not marked by this scan are considered stale.
        result = await self.collection.delete_many(
            {
                "repository_id": repository_id,
                "last_seen_scan_id": {"$ne": scan_id},
            }
        )

        return result.deleted_count

    async def get_by_id(
        self,
        file_id: ObjectId,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> IndexedFileModel | None:
        """Retrieve a file within an owned repository."""

        if not await self._verify_ownership(repository_id, user_id):
            return None

        document = await self.collection.find_one(
            {
                "_id": file_id,
                "repository_id": repository_id,
            }
        )

        if document is None:
            return None

        return IndexedFileModel.model_validate(document)

    async def get_by_path(
        self,
        repository_id: ObjectId,
        path: str,
        user_id: ObjectId,
    ) -> IndexedFileModel | None:
        """Find a file using its path within a repository."""

        if not await self._verify_ownership(repository_id, user_id):
            return None

        document = await self.collection.find_one(
            {
                "repository_id": repository_id,
                "path": path,
            }
        )

        if document is None:
            return None

        return IndexedFileModel.model_validate(document)

    async def list_by_repository(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 50,
    ) -> list[IndexedFileModel]:
        """List indexed files belonging to an owned repository."""

        if not await self._verify_ownership(repository_id, user_id):
            return []

        if skip < 0 or not 1 <= limit <= 200:
            raise ValueError("Invalid pagination parameters.")

        cursor = (
            self.collection.find(
                {"repository_id": repository_id}
            )
            .sort("path", ASCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            IndexedFileModel.model_validate(document)
            for document in documents
        ]

    async def update_parsing_status(
        self,
        file_id: ObjectId,
        repository_id: ObjectId,
        user_id: ObjectId,
        status: ParsingStatus,
    ) -> IndexedFileModel | None:
        """Update the parsing status of an indexed file."""

        if not await self._verify_ownership(repository_id, user_id):
            return None

        await self.collection.update_one(
            {
                "_id": file_id,
                "repository_id": repository_id,
            },
            {
                "$set": {
                    "parsing_status": status,
                }
            },
        )

        return await self.get_by_id(
            file_id,
            repository_id,
            user_id,
        )

    async def delete(
        self,
        file_id: ObjectId,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Delete a file from an owned repository."""

        if not await self._verify_ownership(repository_id, user_id):
            return False

        result = await self.collection.delete_one(
            {
                "_id": file_id,
                "repository_id": repository_id,
            }
        )

        return result.deleted_count == 1
