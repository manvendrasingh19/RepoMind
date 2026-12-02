
import asyncio

from bson import ObjectId

from app.repositories.indexing_job_repository import (
    IndexingJobRepository,
)
from app.services.repository_clone_service import (
    RepositoryCloneService,
)
from app.workers.celery_app import celery_app
from app.workers.database import WorkerDatabase


async def _check_worker_infrastructure() -> dict:
    database = WorkerDatabase()

    try:
        await database.connect()

        return {
            "status": "healthy",
            "mongodb": "connected",
            "application": "RepoMind",
        }
    finally:
        await database.close()


@celery_app.task(name="repomind.health_check")
def worker_health_check() -> dict:
    """Verify that a Celery worker can connect to MongoDB."""

    return asyncio.run(_check_worker_infrastructure())


async def _index_repository(
    job_id: str,
    user_id: str,
) -> dict:
    database = WorkerDatabase()

    try:
        db = await database.connect()

        parsed_job_id = ObjectId(job_id)
        parsed_user_id = ObjectId(user_id)

        jobs = IndexingJobRepository(db)

        job = await jobs.claim_job(
            parsed_job_id,
            parsed_user_id,
        )

        if job is None:
            return {
                "status": "skipped",
                "reason": "Job is unavailable or already claimed.",
                "job_id": job_id,
            }

        try:
            clone_service = RepositoryCloneService(db)

            workspace = await clone_service.clone_repository(
                job.repository_id,
                parsed_user_id,
            )

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                10,
            )

            return {
                "status": "cloned",
                "job_id": job_id,
                "workspace": str(workspace),
                "progress": 10,
            }

        except Exception as exc:
            try:
                await jobs.update_status(
                    parsed_job_id,
                    parsed_user_id,
                    status="failed",
                    error=str(exc)[:1000],
                )
            except ValueError:
                # Preserve the original processing exception.
                pass

            raise

    finally:
        await database.close()


@celery_app.task(
    bind=True,
    name="repomind.index_repository",
)
def index_repository(self, job_id: str, user_id: str) -> dict:
    """Claim an indexing job and clone its GitHub repository."""

    return asyncio.run(
        _index_repository(job_id, user_id)
    )
