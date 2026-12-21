
from datetime import UTC, datetime, timedelta

from bson import ObjectId
from pymongo import DESCENDING
from pymongo.asynchronous.database import AsyncDatabase

from app.models.repository import IndexingStatus, RepositoryModel


class RepositoryRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["repositories"]
        self.snapshots = database["indexing_snapshots"]

    async def create(
        self,
        repository: RepositoryModel,
    ) -> RepositoryModel:
        """Create a repository for a user."""

        document = repository.model_dump(
            by_alias=True,
            mode="python",
        )

        result = await self.collection.insert_one(document)

        created = await self.collection.find_one(
            {"_id": result.inserted_id}
        )

        if created is None:
            raise RuntimeError("Failed to retrieve the created repository.")

        return RepositoryModel.model_validate(created)

    async def get_by_id(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> RepositoryModel | None:
        """Retrieve a repository belonging to a specific user."""

        document = await self.collection.find_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            }
        )

        if document is None:
            return None

        return RepositoryModel.model_validate(document)

    async def get_by_github_repo_id(
        self,
        github_repo_id: int,
        user_id: ObjectId,
    ) -> RepositoryModel | None:
        """Find a user's repository using its GitHub ID."""

        document = await self.collection.find_one(
            {
                "github_repo_id": github_repo_id,
                "user_id": user_id,
            }
        )

        if document is None:
            return None

        return RepositoryModel.model_validate(document)

    async def list_by_user(
        self,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 20,
    ) -> list[RepositoryModel]:
        """List repositories belonging to a user."""

        if skip < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid pagination parameters.")

        cursor = (
            self.collection.find({"user_id": user_id})
            .sort("updated_at", DESCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            RepositoryModel.model_validate(document)
            for document in documents
        ]

    async def update_indexing_status(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        status: IndexingStatus,
        indexed_commit_sha: str | None = None,
    ) -> RepositoryModel | None:
        """Update indexing status for a user's repository."""

        updates = {
            "indexing_status": status,
            "updated_at": datetime.now(UTC),
        }

        if indexed_commit_sha is not None:
            updates["indexed_commit_sha"] = indexed_commit_sha

        await self.collection.update_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            },
            {"$set": updates},
        )

        return await self.get_by_id(repository_id, user_id)


    async def acquire_indexing_lock(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        job_id: ObjectId,
        lock_id: str,
        lease_seconds: int = 300,
        require_queued: bool = False,
    ) -> bool:
        """Atomically acquire an indexing lease for an owned repository."""

        if not lock_id:
            raise ValueError("Lock ID cannot be empty.")

        if lease_seconds <= 0:
            raise ValueError("Lease duration must be positive.")

        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=lease_seconds)

        query = {
            "_id": repository_id,
            "user_id": user_id,
            "$or": [
                {"indexing_lock_expires_at": {"$exists": False}},
                {"indexing_lock_expires_at": None},
                {"indexing_lock_expires_at": {"$lte": now}},
                {
                    "indexing_lock_id": lock_id,
                    "indexing_lock_job_id": job_id,
                },
            ],
        }

        if require_queued:
            query["indexing_status"] = IndexingStatus.QUEUED.value
            query["indexing_job_id"] = job_id

        result = await self.collection.update_one(
            query,
            {
                "$set": {
                    "indexing_lock_id": lock_id,
                    "indexing_lock_job_id": job_id,
                    "indexing_lock_expires_at": expires_at,
                    "indexing_status": IndexingStatus.INDEXING.value,
                    "updated_at": now,
                },
                "$unset": {
                    "indexing_job_id": "",
                },
            },
        )

        return result.modified_count == 1

        return result.matched_count == 1


    async def renew_indexing_lock(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        job_id: ObjectId,
        lock_id: str,
        lease_seconds: int = 300,
    ) -> bool:
        """Extend an active indexing lease owned by this worker."""

        if not lock_id:
            raise ValueError("Lock ID cannot be empty.")

        if lease_seconds <= 0:
            raise ValueError("Lease duration must be positive.")

        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=lease_seconds)

        result = await self.collection.update_one(
            {
                "_id": repository_id,
                "user_id": user_id,
                "indexing_lock_id": lock_id,
                "indexing_lock_job_id": job_id,
                "indexing_lock_expires_at": {"$gt": now},
            },
            {
                "$set": {
                    "indexing_lock_expires_at": expires_at,
                }
            },
        )

        return result.matched_count == 1

    async def fail_indexing_with_lock(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        job_id: ObjectId,
        lock_id: str,
    ) -> bool:
        """Mark indexing as failed and release the lease atomically."""

        if not lock_id:
            raise ValueError("Lock ID cannot be empty.")

        result = await self.collection.update_one(
            {
                "_id": repository_id,
                "user_id": user_id,
                "indexing_lock_id": lock_id,
                "indexing_lock_job_id": job_id,
                "$expr": {
                    "$gt": [
                        "$indexing_lock_expires_at",
                        "$$NOW",
                    ]
                },
            },
            {
                "$set": {
                    "indexing_status": IndexingStatus.FAILED.value,
                },
                "$currentDate": {
                    "updated_at": True,
                },
                "$unset": {
                    "indexing_lock_id": "",
                    "indexing_lock_job_id": "",
                    "indexing_lock_expires_at": "",
                },
            },
        )

        return result.modified_count == 1

    async def release_indexing_lock(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        job_id: ObjectId,
        lock_id: str,
    ) -> bool:
        """Release an indexing lease only when this worker owns it."""

        if not lock_id:
            raise ValueError("Lock ID cannot be empty.")

        result = await self.collection.update_one(
            {
                "_id": repository_id,
                "user_id": user_id,
                "indexing_lock_id": lock_id,
                "indexing_lock_job_id": job_id,
            },
            {
                "$unset": {
                    "indexing_lock_id": "",
                    "indexing_lock_job_id": "",
                    "indexing_lock_expires_at": "",
                }
            },
        )

        return result.modified_count == 1

    async def activate_snapshot(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        scan_id: ObjectId,
        job_id: ObjectId,
        lock_id: str,
    ) -> bool:
        """Atomically activate a ready snapshot and release its lease."""

        if not lock_id:
            raise ValueError("Lock ID cannot be empty.")

        # A snapshot must belong to this user and repository,
        # and must already have reached the ready state.
        snapshot = await self.snapshots.find_one(
            {
                "_id": scan_id,
                "repository_id": repository_id,
                "requested_by": user_id,
                "job_id": job_id,
                "attempt_id": lock_id,
                "status": "ready",
            },
            {"commit_sha": 1},
        )

        if snapshot is None:
            return False

        result = await self.collection.update_one(
            {
                "_id": repository_id,
                "user_id": user_id,
                "indexing_lock_id": lock_id,
                "indexing_lock_job_id": job_id,
                "$expr": {
                    "$gt": [
                        "$indexing_lock_expires_at",
                        "$$NOW",
                    ]
                },
            },
            {
                "$set": {
                    "active_scan_id": scan_id,
                    "indexed_commit_sha": snapshot["commit_sha"],
                    "indexing_status": IndexingStatus.COMPLETED.value,
                },
                "$currentDate": {
                    "updated_at": True,
                },
                "$unset": {
                    "indexing_lock_id": "",
                    "indexing_lock_job_id": "",
                    "indexing_lock_expires_at": "",
                },
            },
        )

        return result.modified_count == 1

    async def delete(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
        """Delete a repository belonging to a specific user."""

        result = await self.collection.delete_one(
            {
                "_id": repository_id,
                "user_id": user_id,
            }
        )

        return result.deleted_count == 1

    async def queue_indexing(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        job_id: ObjectId,
    ) -> bool:
        """Atomically reserve an idle repository for one indexing job."""

        now = datetime.now(UTC)

        result = await self.collection.update_one(
            {
                "_id": repository_id,
                "user_id": user_id,
                "indexing_status": {
                    "$in": [
                        IndexingStatus.PENDING.value,
                        IndexingStatus.COMPLETED.value,
                        IndexingStatus.FAILED.value,
                    ]
                },
                "$or": [
                    {"indexing_lock_expires_at": {"$exists": False}},
                    {"indexing_lock_expires_at": None},
                    {"indexing_lock_expires_at": {"$lte": now}},
                ],
            },
            {
                "$set": {
                    "indexing_status": IndexingStatus.QUEUED.value,
                    "indexing_job_id": job_id,
                    "updated_at": now,
                }
            },
        )

        return result.modified_count == 1

    async def fail_queued_indexing(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        job_id: ObjectId,
    ) -> bool:
        """Fail a queued attempt only when its job still owns the reservation."""

        result = await self.collection.update_one(
            {
                "_id": repository_id,
                "user_id": user_id,
                "indexing_job_id": job_id,
                "indexing_status": IndexingStatus.QUEUED.value,
            },
            {
                "$set": {
                    "indexing_status": IndexingStatus.FAILED.value,
                    "updated_at": datetime.now(UTC),
                },
                "$unset": {
                    "indexing_job_id": "",
                },
            },
        )

        return result.modified_count == 1