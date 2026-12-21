
from datetime import UTC, datetime

from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.models.indexing_snapshot import (
    IndexingSnapshotModel,
    SnapshotStatus,
)


class IndexingSnapshotRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["indexing_snapshots"]
        self.repositories = database["repositories"]

    async def _verify_ownership(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Verify ownership of the parent repository."""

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
        snapshot: IndexingSnapshotModel,
    ) -> IndexingSnapshotModel:
        """Create a new building snapshot for an owned repository."""

        if SnapshotStatus(snapshot.status) != SnapshotStatus.BUILDING:
            raise ValueError(
                "New snapshots must start in the building state."
            )

        if snapshot.job_id is None or not snapshot.attempt_id:
            raise ValueError(
                "New snapshots must identify their indexing job and attempt."
            )

        has_access = await self._verify_ownership(
            snapshot.repository_id,
            snapshot.requested_by,
        )

        if not has_access:
            raise PermissionError("Repository access denied.")

        document = snapshot.model_dump(
            by_alias=True,
            mode="python",
        )

        await self.collection.insert_one(document)

        return IndexingSnapshotModel.model_validate(document)

    async def get_by_id(
        self,
        snapshot_id: ObjectId,
        user_id: ObjectId,
    ) -> IndexingSnapshotModel | None:
        """Retrieve a snapshot belonging to an owned repository."""

        document = await self.collection.find_one(
            {
                "_id": snapshot_id,
                "requested_by": user_id,
            }
        )

        if document is None:
            return None

        has_access = await self._verify_ownership(
            document["repository_id"],
            user_id,
        )

        if not has_access:
            return None

        return IndexingSnapshotModel.model_validate(document)

    async def update_statistics(
        self,
        snapshot_id: ObjectId,
        user_id: ObjectId,
        discovered_file_count: int,
        eligible_file_count: int,
        indexed_file_count: int,
        excluded_file_count: int,
        oversized_file_count: int,
        binary_file_count: int,
    ) -> IndexingSnapshotModel | None:
        """Update scan statistics while the snapshot is building."""

        statistics = {
            "discovered_file_count": discovered_file_count,
            "eligible_file_count": eligible_file_count,
            "indexed_file_count": indexed_file_count,
            "excluded_file_count": excluded_file_count,
            "oversized_file_count": oversized_file_count,
            "binary_file_count": binary_file_count,
        }

        if any(
            not isinstance(value, int) or value < 0
            for value in statistics.values()
        ):
            raise ValueError(
                "Snapshot statistics must be non-negative integers."
            )

        if eligible_file_count > discovered_file_count:
            raise ValueError(
                "Eligible file count cannot exceed discovered files."
            )

        if indexed_file_count > eligible_file_count:
            raise ValueError(
                "Indexed file count cannot exceed eligible files."
            )

        snapshot = await self.get_by_id(snapshot_id, user_id)

        if snapshot is None:
            return None

        result = await self.collection.update_one(
            {
                "_id": snapshot_id,
                "requested_by": user_id,
                "status": SnapshotStatus.BUILDING.value,
            },
            {"$set": statistics},
        )

        if result.matched_count == 0:
            return None

        return await self.get_by_id(snapshot_id, user_id)

    async def mark_ready(
        self,
        snapshot_id: ObjectId,
        user_id: ObjectId,
    ) -> IndexingSnapshotModel | None:
        """Mark a successfully completed snapshot as ready."""

        snapshot = await self.get_by_id(snapshot_id, user_id)

        if snapshot is None:
            return None

        now = datetime.now(UTC)

        result = await self.collection.update_one(
            {
                "_id": snapshot_id,
                "requested_by": user_id,
                "status": SnapshotStatus.BUILDING.value,
            },
            {
                "$set": {
                    "status": SnapshotStatus.READY.value,
                    "completed_at": now,
                    "error": None,
                }
            },
        )

        if result.modified_count == 0:
            return None

        return await self.get_by_id(snapshot_id, user_id)

    async def mark_failed(
        self,
        snapshot_id: ObjectId,
        user_id: ObjectId,
        error: str,
    ) -> IndexingSnapshotModel | None:
        """Mark an incomplete snapshot as failed."""

        snapshot = await self.get_by_id(snapshot_id, user_id)

        if snapshot is None:
            return None

        now = datetime.now(UTC)

        result = await self.collection.update_one(
            {
                "_id": snapshot_id,
                "requested_by": user_id,
                "status": SnapshotStatus.BUILDING.value,
            },
            {
                "$set": {
                    "status": SnapshotStatus.FAILED.value,
                    "completed_at": now,
                    "error": error[:1000] or "Snapshot indexing failed.",
                }
            },
        )

        if result.modified_count == 0:
            return None

        return await self.get_by_id(snapshot_id, user_id)
