from datetime import UTC, datetime

from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.models.embedding_index import (
    EmbeddingIndexModel,
    EmbeddingIndexStatus,
)
from app.models.indexing_snapshot import SnapshotStatus


class EmbeddingIndexRepository:
    """Persist snapshot-specific embedding indexing status."""

    def __init__(self, database: AsyncDatabase):
        self.collection = database["embedding_indexes"]
        self.snapshots = database["indexing_snapshots"]
        self.repositories = database["repositories"]

    async def _verify_snapshot_access(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        require_building: bool = False,
        allow_ready: bool = False,
    ) -> bool:
        snapshot_filter = {
            "_id": scan_id,
            "repository_id": repository_id,
            "requested_by": user_id,
        }

        if require_building:
            snapshot_filter["status"] = SnapshotStatus.BUILDING.value
        elif allow_ready:
            snapshot_filter["status"] = {
                "$in": [
                    SnapshotStatus.BUILDING.value,
                    SnapshotStatus.READY.value,
                ]
            }

        snapshot = await self.snapshots.find_one(
            snapshot_filter,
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

    async def start_indexing(
        self,
        record: EmbeddingIndexModel,
        user_id: ObjectId,
    ) -> None:
        """Create or reset embedding progress for a BUILDING snapshot."""

        if not await self._verify_snapshot_access(
            record.repository_id,
            record.scan_id,
            user_id,
            allow_ready=True,
        ):
            raise PermissionError("Building snapshot access denied.")

        now = datetime.now(UTC)

        await self.collection.update_one(
            {
                "repository_id": record.repository_id,
                "scan_id": record.scan_id,
            },
            {
                "$set": {
                    "status": EmbeddingIndexStatus.RUNNING.value,
                    "embedding_model": record.embedding_model,
                    "embedding_dimension": record.embedding_dimension,
                    "total_chunks": 0,
                    "indexed_chunks": 0,
                    "error": None,
                    "started_at": now,
                    "completed_at": None,
                    "updated_at": now,
                },
                "$setOnInsert": {
                    "_id": record.id,
                    "created_at": record.created_at,
                },
            },
            upsert=True,
        )

    async def update_progress(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        total_chunks: int,
        indexed_chunks: int,
    ) -> bool:
        """Update progress while the embedding operation is running."""

        if (
            total_chunks < 0
            or indexed_chunks < 0
            or indexed_chunks > total_chunks
        ):
            raise ValueError("Invalid embedding progress values.")

        if not await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
            allow_ready=True,
        ):
            raise PermissionError("Building snapshot access denied.")

        result = await self.collection.update_one(
            {
                "repository_id": repository_id,
                "scan_id": scan_id,
                "status": EmbeddingIndexStatus.RUNNING.value,
            },
            {
                "$set": {
                    "total_chunks": total_chunks,
                    "indexed_chunks": indexed_chunks,
                    "updated_at": datetime.now(UTC),
                }
            },
        )

        return result.matched_count == 1

    async def mark_completed(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        total_chunks: int,
        indexed_chunks: int,
    ) -> bool:
        """Mark embedding indexing completed for a BUILDING snapshot."""

        if total_chunks < 0 or indexed_chunks != total_chunks:
            raise ValueError("Embedding indexing is incomplete.")

        if not await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
            allow_ready=True,
        ):
            raise PermissionError("Building snapshot access denied.")

        now = datetime.now(UTC)

        result = await self.collection.update_one(
            {
                "repository_id": repository_id,
                "scan_id": scan_id,
                "status": EmbeddingIndexStatus.RUNNING.value,
            },
            {
                "$set": {
                    "status": EmbeddingIndexStatus.COMPLETED.value,
                    "total_chunks": total_chunks,
                    "indexed_chunks": indexed_chunks,
                    "error": None,
                    "completed_at": now,
                    "updated_at": now,
                }
            },
        )

        return result.matched_count == 1

    async def mark_failed(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        error: str,
    ) -> bool:
        """Record embedding failure without changing AST snapshot status."""

        if not await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
            allow_ready=True,
        ):
            raise PermissionError("Snapshot access denied.")

        result = await self.collection.update_one(
            {
                "repository_id": repository_id,
                "scan_id": scan_id,
                "status": {"$ne": EmbeddingIndexStatus.COMPLETED.value},
            },
            {
                "$set": {
                    "status": EmbeddingIndexStatus.FAILED.value,
                    "error": error[:1000],
                    "updated_at": datetime.now(UTC),
                }
            },
        )

        return result.matched_count == 1

    async def get_by_snapshot(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
    ) -> EmbeddingIndexModel | None:
        """Retrieve embedding status after verifying snapshot ownership."""

        if not await self._verify_snapshot_access(
            repository_id,
            scan_id,
            user_id,
        ):
            return None

        document = await self.collection.find_one(
            {
                "repository_id": repository_id,
                "scan_id": scan_id,
            }
        )

        if document is None:
            return None

        return EmbeddingIndexModel.model_validate(document)
