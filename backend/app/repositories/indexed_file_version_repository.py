
from bson import ObjectId
from pymongo import ASCENDING, UpdateOne
from pymongo.asynchronous.database import AsyncDatabase

from app.models.indexed_file_version import (
    FileVersionParsingStatus,
    IndexedFileVersionModel,
)
from app.models.indexing_snapshot import SnapshotStatus


class IndexedFileVersionRepository:
    BULK_BATCH_SIZE = 500

    def __init__(self, database: AsyncDatabase):
        self.collection = database["indexed_file_versions"]
        self.snapshots = database["indexing_snapshots"]
        self.repositories = database["repositories"]

    async def _verify_snapshot_access(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Verify ownership of the repository and snapshot."""

        snapshot = await self.snapshots.find_one(
            {
                "_id": scan_id,
                "repository_id": repository_id,
                "requested_by": user_id,
            },
            {"_id": 1},
        )

        if snapshot is None:
            return False

        repository = await self.repositories.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"_id": 1},
        )

        return repository is not None

    async def upsert_many(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        indexed_files: list[IndexedFileVersionModel],
        user_id: ObjectId,
    ) -> dict[str, int]:
        """Bulk upsert file versions into a building snapshot."""

        snapshot = await self.snapshots.find_one(
            {
                "_id": scan_id,
                "repository_id": repository_id,
                "requested_by": user_id,
                "status": SnapshotStatus.BUILDING.value,
            },
            {"_id": 1},
        )

        if snapshot is None:
            raise PermissionError(
                "Building snapshot does not exist or access is denied."
            )

        repository = await self.repositories.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"_id": 1},
        )

        if repository is None:
            raise PermissionError("Repository access denied.")

        if any(
            item.repository_id != repository_id
            or item.scan_id != scan_id
            for item in indexed_files
        ):
            raise ValueError(
                "All files must belong to the specified repository "
                "and snapshot."
            )

        paths = [item.path for item in indexed_files]

        if len(paths) != len(set(paths)):
            raise ValueError(
                "Duplicate file paths found in the bulk operation."
            )

        statistics = {
            "submitted": len(indexed_files),
            "matched": 0,
            "modified": 0,
            "upserted": 0,
        }

        for offset in range(
            0,
            len(indexed_files),
            self.BULK_BATCH_SIZE,
        ):
            batch = indexed_files[
                offset:offset + self.BULK_BATCH_SIZE
            ]

            operations = []

            for item in batch:
                content_unchanged = {
                    "$eq": [
                        "$content_hash",
                        {"$literal": item.content_hash},
                    ]
                }

                update_pipeline = [
                    {
                        "$set": {
                            "repository_id": {
                                "$literal": repository_id,
                            },
                            "scan_id": {
                                "$literal": scan_id,
                            },
                            "path": {
                                "$literal": item.path,
                            },
                            "language": {
                                "$literal": item.language,
                            },
                            "blob_sha": {
                                "$literal": item.blob_sha,
                            },
                            "content_hash": {
                                "$literal": item.content_hash,
                            },
                            "size": {
                                "$literal": item.size,
                            },
                            "parsing_status": {
                                "$cond": [
                                    content_unchanged,
                                    {
                                        "$ifNull": [
                                            "$parsing_status",
                                            FileVersionParsingStatus.PENDING.value,
                                        ]
                                    },
                                    FileVersionParsingStatus.PENDING.value,
                                ]
                            },
                            "indexed_at": {
                                "$cond": [
                                    content_unchanged,
                                    {
                                        "$ifNull": [
                                            "$indexed_at",
                                            "$$NOW",
                                        ]
                                    },
                                    "$$NOW",
                                ]
                            },
                        }
                    }
                ]

                operations.append(
                    UpdateOne(
                        {
                            "repository_id": repository_id,
                            "scan_id": scan_id,
                            "path": item.path,
                        },
                        update_pipeline,
                        upsert=True,
                    )
                )

            result = await self.collection.bulk_write(
                operations,
                ordered=False,
            )

            statistics["matched"] += result.matched_count
            statistics["modified"] += result.modified_count
            statistics["upserted"] += result.upserted_count

        return statistics

    async def update_parsing_status(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        file_version_id: ObjectId,
        user_id: ObjectId,
        status: FileVersionParsingStatus,
    ) -> bool:
        """Safely transition a file's parsing status in a building snapshot."""

        status = FileVersionParsingStatus(status)

        allowed_previous_statuses = {
            FileVersionParsingStatus.PARSING: {
                FileVersionParsingStatus.PENDING,
                FileVersionParsingStatus.FAILED,
            },
            FileVersionParsingStatus.COMPLETED: {
                FileVersionParsingStatus.PARSING,
            },
            FileVersionParsingStatus.FAILED: {
                FileVersionParsingStatus.PARSING,
            },
            FileVersionParsingStatus.SKIPPED: {
                FileVersionParsingStatus.PENDING,
            },
        }

        previous_statuses = allowed_previous_statuses.get(status)

        if not previous_statuses:
            raise ValueError(
                f"Transition to {status.value} is not allowed."
            )

        snapshot = await self.snapshots.find_one(
            {
                "_id": scan_id,
                "repository_id": repository_id,
                "requested_by": user_id,
                "status": SnapshotStatus.BUILDING.value,
            },
            {"_id": 1},
        )

        if snapshot is None:
            raise PermissionError(
                "Building snapshot does not exist or access is denied."
            )

        repository = await self.repositories.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"_id": 1},
        )

        if repository is None:
            raise PermissionError("Repository access denied.")

        file_filter = {
            "_id": file_version_id,
            "repository_id": repository_id,
            "scan_id": scan_id,
        }

        existing = await self.collection.find_one(
            file_filter,
            {"parsing_status": 1},
        )

        if existing is None:
            return False

        if existing.get("parsing_status") == status.value:
            return True

        result = await self.collection.update_one(
            {
                **file_filter,
                "parsing_status": {
                    "$in": [
                        previous.value
                        for previous in previous_statuses
                    ]
                },
            },
            {
                "$set": {
                    "parsing_status": status.value,
                }
            },
        )

        if result.matched_count:
            return True

        # Handle a concurrent worker completing the same transition.
        updated = await self.collection.find_one(
            file_filter,
            {"parsing_status": 1},
        )

        return (
            updated is not None
            and updated.get("parsing_status") == status.value
        )

    async def list_by_snapshot(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 100,
    ) -> list[IndexedFileVersionModel]:
        """Retrieve files belonging to an authorized snapshot."""

        if skip < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid pagination parameters.")

        if not await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
        ):
            return []

        cursor = (
            self.collection.find(
                {
                    "repository_id": repository_id,
                    "scan_id": scan_id,
                }
            )
            .sort("path", ASCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            IndexedFileVersionModel.model_validate(document)
            for document in documents
        ]

    async def list_active_by_repository(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 100,
    ) -> list[IndexedFileVersionModel]:
        """Retrieve files belonging to the active repository snapshot."""

        if skip < 0 or not 1 <= limit <= 500:
            raise ValueError("Invalid pagination parameters.")

        repository = await self.repositories.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"active_scan_id": 1},
        )

        if repository is None or not repository.get("active_scan_id"):
            return []

        return await self.list_by_snapshot(
            repository_id=repository_id,
            scan_id=repository["active_scan_id"],
            user_id=user_id,
            skip=skip,
            limit=limit,
        )
