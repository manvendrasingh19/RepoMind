from datetime import UTC, datetime

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app.models.indexing_job import IndexingJobModel, JobStatus


class IndexingJobRepository:
    def __init__(self, database: AsyncDatabase):
        self.collection = database["indexing_jobs"]
        self.repositories = database["repositories"]

    async def _verify_repository_access(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
    ) -> bool:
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
        job: IndexingJobModel,
    ) -> IndexingJobModel:
        has_access = await self._verify_repository_access(
            job.repository_id,
            job.requested_by,
        )

        if not has_access:
            raise PermissionError(
                "Repository does not exist or access is denied."
            )

        job_data = job.model_dump(
            by_alias=True,
            mode="python",
        )

        await self.collection.insert_one(job_data)

        return IndexingJobModel.model_validate(job_data)

    async def claim_job(
        self,
        job_id: ObjectId,
        user_id: ObjectId,
    ) -> IndexingJobModel | None:
        """Atomically claim a queued indexing job."""

        job = await self.collection.find_one(
            {
                "_id": job_id,
                "requested_by": user_id,
            },
            {"repository_id": 1},
        )

        if job is None:
            return None

        has_access = await self._verify_repository_access(
            job["repository_id"],
            user_id,
        )

        if not has_access:
            return None

        now = datetime.now(UTC)

        document = await self.collection.find_one_and_update(
            {
                "_id": job_id,
                "requested_by": user_id,
                "status": JobStatus.QUEUED.value,
            },
            {
                "$set": {
                    "status": JobStatus.RUNNING.value,
                    "started_at": now,
                    "error": None,
                }
            },
            return_document=ReturnDocument.AFTER,
        )

        if document is None:
            return None

        await self.repositories.update_one(
            {"_id": document["repository_id"]},
            {
                "$set": {
                    "indexing_status": "indexing",
                    "updated_at": now,
                }
            },
        )

        return IndexingJobModel.model_validate(document)

    async def get_by_id(
        self,
        job_id: ObjectId,
        user_id: ObjectId,
    ) -> IndexingJobModel | None:
        document = await self.collection.find_one(
            {"_id": job_id}
        )

        if document is None:
            return None

        has_access = await self._verify_repository_access(
            document["repository_id"],
            user_id,
        )

        if not has_access:
            return None

        return IndexingJobModel.model_validate(document)

    async def list_by_repository(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        skip: int = 0,
        limit: int = 20,
    ) -> list[IndexingJobModel]:
        if skip < 0:
            raise ValueError("skip cannot be negative.")

        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100.")

        has_access = await self._verify_repository_access(
            repository_id,
            user_id,
        )

        if not has_access:
            return []

        cursor = (
            self.collection.find(
                {"repository_id": repository_id}
            )
            .sort("created_at", DESCENDING)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit)

        return [
            IndexingJobModel.model_validate(document)
            for document in documents
        ]

    async def update_progress(
        self,
        job_id: ObjectId,
        user_id: ObjectId,
        progress: int,
    ) -> IndexingJobModel | None:
        if not 0 <= progress <= 100:
            raise ValueError("Progress must be between 0 and 100.")

        job = await self.get_by_id(job_id, user_id)

        if job is None:
            return None

        current_status = JobStatus(job.status)

        if current_status != JobStatus.RUNNING:
            raise ValueError(
                "Progress can only be updated for running jobs."
            )

        await self.collection.update_one(
            {
                "_id": job_id,
                "repository_id": job.repository_id,
                "status": current_status.value,
            },
            {
                "$set": {"progress": progress}
            },
        )

        return await self.get_by_id(job_id, user_id)

    async def update_status(
        self,
        job_id: ObjectId,
        user_id: ObjectId,
        status: JobStatus,
        error: str | None = None,
        indexed_commit_sha: str | None = None,
    ) -> IndexingJobModel | None:
        status = JobStatus(status)

        job = await self.get_by_id(job_id, user_id)

        if job is None:
            return None

        current_status = JobStatus(job.status)

        if current_status in (JobStatus.COMPLETED, JobStatus.FAILED):
            raise ValueError("Terminal jobs cannot be updated.")

        now = datetime.now(UTC)
        updates: dict = {"status": status.value}

        if status == JobStatus.RUNNING:
            updates["started_at"] = job.started_at or now
            updates["error"] = None

        elif status == JobStatus.COMPLETED:
            updates["progress"] = 100
            updates["completed_at"] = now
            updates["error"] = None

        elif status == JobStatus.FAILED:
            updates["completed_at"] = now
            updates["error"] = error or "Indexing failed."

        result = await self.collection.update_one(
            {
                "_id": job_id,
                "repository_id": job.repository_id,
                "status": current_status.value,
            },
            {"$set": updates},
        )

        if result.modified_count == 0:
            return None

        if status in (JobStatus.COMPLETED, JobStatus.FAILED):
            repository_updates = {
                "indexing_status": (
                    "completed"
                    if status == JobStatus.COMPLETED
                    else "failed"
                ),
                "updated_at": now,
            }

            if status == JobStatus.COMPLETED and indexed_commit_sha:
                repository_updates["indexed_commit_sha"] = (
                    indexed_commit_sha
                )

            await self.repositories.update_one(
                {"_id": job.repository_id},
                {"$set": repository_updates},
            )

        elif status == JobStatus.RUNNING:
            await self.repositories.update_one(
                {"_id": job.repository_id},
                {
                    "$set": {
                        "indexing_status": "indexing",
                        "updated_at": now,
                    }
                },
            )

        return await self.get_by_id(job_id, user_id)

    async def get_next_queued(self) -> IndexingJobModel | None:
        document = await self.collection.find_one(
            {"status": JobStatus.QUEUED.value},
            sort=[
                ("created_at", ASCENDING),
                ("_id", ASCENDING),
            ],
        )

        return (
            IndexingJobModel.model_validate(document)
            if document
            else None
        )
