import asyncio
import logging
from uuid import uuid4

from bson import ObjectId
from qdrant_client import AsyncQdrantClient

from app.core.config import settings
from app.models.indexing_job import JobStatus
from app.models.indexing_snapshot import (
    IndexingSnapshotModel,
    SnapshotStatus,
)
from app.repositories.indexing_job_repository import (
    IndexingJobRepository,
)
from app.repositories.indexing_snapshot_repository import (
    IndexingSnapshotRepository,
)
from app.repositories.repository_repository import RepositoryRepository
from app.services.repository_clone_service import (
    RepositoryCloneService,
)
from app.services.repository_dependency_resolver import (
    RepositoryDependencyResolver,
)
from app.services.repository_embedding_service import (
    RepositoryEmbeddingService,
)
from app.services.repository_indexing_service import (
    RepositoryIndexingService,
)
from app.services.repository_scanner_service import (
    RepositoryScannerService,
)
from app.workers.celery_app import celery_app
from app.workers.database import WorkerDatabase

logger = logging.getLogger(__name__)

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

INDEXING_LEASE_SECONDS = 300
LEASE_RENEW_INTERVAL_SECONDS = 60


async def _maintain_indexing_lease(
    repositories: RepositoryRepository,
    repository_id: ObjectId,
    user_id: ObjectId,
    job_id: ObjectId,
    lock_id: str,
    stop_event: asyncio.Event,
) -> None:
    """Keep the repository indexing lease alive during worker execution."""

    while True:
        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=LEASE_RENEW_INTERVAL_SECONDS,
            )
            return

        except TimeoutError:
            renewed = await repositories.renew_indexing_lock(
                repository_id=repository_id,
                user_id=user_id,
                job_id=job_id,
                lock_id=lock_id,
                lease_seconds=INDEXING_LEASE_SECONDS,
            )

            if not renewed:
                raise RuntimeError(
                    "Repository indexing lease was lost."
                )


async def _ensure_lease_is_valid(
    heartbeat_task: asyncio.Task,
) -> None:
    """Propagate heartbeat failures before continuing indexing."""

    if heartbeat_task.done():
        await heartbeat_task

async def _index_repository(
    job_id: str,
    user_id: str,
) -> dict:
    database = WorkerDatabase()
    qdrant_client: AsyncQdrantClient | None = None

    heartbeat_task: asyncio.Task | None = None
    stop_event = asyncio.Event()

    snapshot_id: ObjectId | None = None
    lock_id: str | None = None
    lock_acquired = False
    snapshot_activated = False
    claimed_job = None
    processing_handler_started = False
    embedding_result = {
        "status": "not_started",
        "total_chunks": 0,
        "indexed_chunks": 0,
    }

    try:
        db = await database.connect()

        parsed_job_id = ObjectId(job_id)
        parsed_user_id = ObjectId(user_id)

        jobs = IndexingJobRepository(db)
        repositories = RepositoryRepository(db)
        snapshots = IndexingSnapshotRepository(db)

        # 1. Atomically claim the queued job.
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
        claimed_job = job
        # 2. Acquire the repository indexing lease.
        lock_id = uuid4().hex

        lock_acquired = await repositories.acquire_indexing_lock(
            repository_id=job.repository_id,
            user_id=parsed_user_id,
            job_id=parsed_job_id,
            lock_id=lock_id,
            lease_seconds=INDEXING_LEASE_SECONDS,
            require_queued=True,
        )

        if not lock_acquired:
            error = (
                "Another indexing operation currently owns "
                "this repository."
            )

            await repositories.fail_queued_indexing(
                repository_id=job.repository_id,
                user_id=parsed_user_id,
                job_id=parsed_job_id,
            )

            await jobs.update_status(
                parsed_job_id,
                parsed_user_id,
                status=JobStatus.FAILED,
                error=error,
            )

            return {
                "status": "failed",
                "reason": error,
                "job_id": job_id,
            }

        # 3. Start the lease heartbeat.
        heartbeat_task = asyncio.create_task(
            _maintain_indexing_lease(
                repositories=repositories,
                repository_id=job.repository_id,
                user_id=parsed_user_id,
                job_id=parsed_job_id,
                lock_id=lock_id,
                stop_event=stop_event,
            )
        )

        indexing = RepositoryIndexingService(db)
        processing_handler_started = True

        try:
            # 4. Clone or synchronize the GitHub repository.
            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                5,
            )

            clone_service = RepositoryCloneService(db)

            workspace = await clone_service.clone_repository(
                job.repository_id,
                parsed_user_id,
                attempt_id=lock_id,
            )

            await _ensure_lease_is_valid(heartbeat_task)

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                15,
            )

            # 5. Scan the repository without blocking the event loop.
            scanner = RepositoryScannerService()

            scan = await asyncio.to_thread(
                scanner.scan_repository,
                job.repository_id,
                workspace_path=workspace,
            )

            await _ensure_lease_is_valid(heartbeat_task)

            # 6. Create a BUILDING snapshot for this commit.
            snapshot = IndexingSnapshotModel(
                repository_id=job.repository_id,
                requested_by=parsed_user_id,
                job_id=parsed_job_id,
                attempt_id=lock_id,
                commit_sha=scan.commit_sha,
            )

            await snapshots.create(snapshot)
            snapshot_id = snapshot.id

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                25,
            )

            # 7. Register every eligible file.
            registration = await indexing.register_snapshot_files(
                scan=scan,
                scan_id=snapshot_id,
                user_id=parsed_user_id,
            )

            await _ensure_lease_is_valid(heartbeat_task)

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                35,
            )

            # 8. Parse source files and persist code symbols.
            extraction = await indexing.parse_and_persist_symbols(
                scan=scan,
                registration=registration,
                scan_id=snapshot_id,
                user_id=parsed_user_id,
            )

            await _ensure_lease_is_valid(heartbeat_task)

            if extraction.failed_files:
                raise RuntimeError(
                    "AST extraction failed for "
                    f"{extraction.failed_files} files: "
                    f"{'; '.join(extraction.errors)[:800]}"
                )

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                65,
            )

            # 9. Create one module symbol per successfully parsed file.
            module_symbols = await indexing.create_module_symbols(
                scan=scan,
                registration=registration,
                extraction=extraction,
                scan_id=snapshot_id,
                user_id=parsed_user_id,
            )

            await _ensure_lease_is_valid(heartbeat_task)

            # 10. Retrieve persisted symbols in bounded batches.
            symbols = []
            skip = 0
            batch_size = 500

            while True:
                batch = await indexing.symbol_versions.list_by_snapshot(
                    repository_id=job.repository_id,
                    scan_id=snapshot_id,
                    user_id=parsed_user_id,
                    skip=skip,
                    limit=batch_size,
                )

                symbols.extend(batch)

                if len(batch) < batch_size:
                    break

                skip += len(batch)
                await _ensure_lease_is_valid(heartbeat_task)

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                72,
            )

            # 11. Resolve repository imports and symbol references.
            resolver = RepositoryDependencyResolver()

            repository_paths = {
                file.path for file in scan.files
            }

            module_result = await asyncio.to_thread(
                resolver.resolve_module_imports,
                job.repository_id,
                snapshot_id,
                extraction.parsed_files,
                module_symbols,
                repository_paths,
            )

            symbol_result = await asyncio.to_thread(
                resolver.resolve_symbol_references,
                job.repository_id,
                snapshot_id,
                extraction.parsed_files,
                symbols,
                module_symbols,
                repository_paths,
            )

            await _ensure_lease_is_valid(heartbeat_task)

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                82,
            )

            # 12. Persist module and symbol dependency edges.
            dependency_result = await indexing.persist_dependencies(
                repository_id=job.repository_id,
                scan_id=snapshot_id,
                user_id=parsed_user_id,
                module_result=module_result,
                symbol_result=symbol_result,
            )

            await _ensure_lease_is_valid(heartbeat_task)

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                88,
            )

            # 13. Generate semantic embeddings independently of AST indexing.
            # Embedding failures must not invalidate a successful AST snapshot.
            try:
                qdrant_client = AsyncQdrantClient(
                    url=settings.qdrant_url,
                    timeout=15,
                )

                embedding_service = RepositoryEmbeddingService(
                    database=db,
                    qdrant_client=qdrant_client,
                )

                embedding_result = await embedding_service.index_snapshot(
                    scan=scan,
                    registration=registration,
                    symbols=symbols,
                    scan_id=snapshot_id,
                    user_id=parsed_user_id,
                )
            except Exception as embedding_error:
                logger.exception(
                    "Unable to initialize repository embedding indexing."
                )
                embedding_result = {
                    "status": "failed",
                    "total_chunks": 0,
                    "indexed_chunks": 0,
                    "error": str(embedding_error)[:1000],
                }

            await _ensure_lease_is_valid(heartbeat_task)

            await jobs.update_progress(
                parsed_job_id,
                parsed_user_id,
                92,
            )

            # 14. Stop the heartbeat before atomic activation.
            # Finalization renews the lease itself during validation.
            stop_event.set()
            await heartbeat_task
            heartbeat_task = None

            # 15. Validate the snapshot and activate it.
            try:
                finalization = await indexing.finalize_snapshot(
                    scan=scan,
                    registration=registration,
                    extraction=extraction,
                    module_symbols=module_symbols,
                    dependency_result=dependency_result,
                    scan_id=snapshot_id,
                    user_id=parsed_user_id,
                    job_id=parsed_job_id,
                    lock_id=lock_id,
                    lease_seconds=INDEXING_LEASE_SECONDS,
                )

            except Exception:
                # The database may have activated the snapshot even
                # though the worker did not receive the response.
                try:
                    snapshot_activated = await _is_snapshot_active(
                        repositories=repositories,
                        snapshots=snapshots,
                        repository_id=job.repository_id,
                        scan_id=snapshot_id,
                        user_id=parsed_user_id,
                    )
                except Exception:
                    logger.exception(
                        "Unable to reconcile the snapshot activation state."
                    )
                    raise

                if not snapshot_activated:
                    raise

                logger.exception(
                    "Activation raised an exception, but MongoDB confirms "
                    "that the snapshot is active."
                )

            else:
                snapshot_activated = finalization.activated

                # Also reconcile an explicit negative activation result.
                if not snapshot_activated:
                    snapshot_activated = await _is_snapshot_active(
                        repositories=repositories,
                        snapshots=snapshots,
                        repository_id=job.repository_id,
                        scan_id=snapshot_id,
                        user_id=parsed_user_id,
                    )

                if not snapshot_activated:
                    raise RuntimeError(
                        "Snapshot could not be activated. "
                        "The previous active snapshot is preserved."
                    )

            # Activation atomically releases the repository lease.
            lock_acquired = False

            # 15. Complete the job, or verify that it was already completed.
            await _complete_job_or_verify(
                jobs=jobs,
                job_id=parsed_job_id,
                user_id=parsed_user_id,
            )

            return {
                "status": "completed",
                "job_id": job_id,
                "repository_id": str(job.repository_id),
                "snapshot_id": str(snapshot_id),
                "commit_sha": scan.commit_sha,
                "workspace": str(workspace),
                "discovered_files": scan.discovered_file_count,
                "eligible_files": registration.total_files,
                "indexed_files": extraction.completed_files,
                "skipped_files": extraction.skipped_files,
                "symbols": len(symbols),
                "module_import_edges": dependency_result.module_import_edges,
                "symbol_edges": dependency_result.symbol_edges,
                "dependencies": dependency_result.total_edges,
                "progress": 100,
                "embedding_index": embedding_result,
            }

        except Exception as exc:
            # Stop the heartbeat without hiding the original failure.
            if heartbeat_task is not None:
                stop_event.set()

                try:
                    await heartbeat_task
                except Exception:
                    logger.exception("Lease heartbeat failed while stopping.")

                heartbeat_task = None

            # A snapshot that has already been activated must not
            # cause the repository itself to be marked FAILED.
            if snapshot_activated:
                try:
                    await _complete_job_or_verify(
                        jobs=jobs,
                        job_id=parsed_job_id,
                        user_id=parsed_user_id,
                    )
                except Exception as recovery_error:
                    logger.exception(
                        "Unable to confirm job completion after "
                        "snapshot activation."
                    )
                    raise RuntimeError(
                        "Snapshot is active, but job completion "
                        "could not be confirmed."
                    ) from recovery_error

                return {
                    "status": "completed",
                    "job_id": job_id,
                    "repository_id": str(job.repository_id),
                    "snapshot_id": str(snapshot_id),
                    "progress": 100,
                    "recovered_job_status": True,
                }

            # Mark the incomplete snapshot as FAILED.
            if snapshot_id is not None:
                try:
                    await snapshots.mark_failed(
                        snapshot_id=snapshot_id,
                        user_id=parsed_user_id,
                        error=str(exc),
                    )
                except Exception:
                    logger.exception("Unable to mark indexing snapshot as failed.")

            # Fail the repository and release only our own valid lease.
            if lock_acquired and lock_id is not None:
                try:
                    await repositories.fail_indexing_with_lock(
                        repository_id=job.repository_id,
                        user_id=parsed_user_id,
                        job_id=parsed_job_id,
                        lock_id=lock_id,
                    )
                except Exception:
                    logger.exception("Unable to fail repository indexing or release its lease.")

            # Record the job failure.
            try:
                await jobs.update_status(
                    parsed_job_id,
                    parsed_user_id,
                    status=JobStatus.FAILED,
                    error=str(exc)[:1000],
                )
            except Exception:
                logger.exception("Unable to record indexing job failure.")

            raise

    except Exception as exc:
        # Handle failures that occur after claiming the job but
        # before the main indexing exception handler starts.
        if claimed_job is not None and not processing_handler_started:

            # Stop any heartbeat that may already have started.
            if heartbeat_task is not None:
                stop_event.set()

                try:
                    await heartbeat_task
                except Exception:
                    logger.exception(
                        "Lease heartbeat failed during early cleanup."
                    )

                heartbeat_task = None

            # Attempt to release only a lease bearing our unique lock ID.
            # This also handles an ambiguous lock-acquisition response.
            if lock_id is not None:
                try:
                    await repositories.fail_indexing_with_lock(
                        repository_id=claimed_job.repository_id,
                        user_id=parsed_user_id,
                        job_id=parsed_job_id,
                        lock_id=lock_id,
                    )
                except Exception:
                    logger.exception(
                        "Unable to clean up an early indexing lease."
                    )

            # Avoid changing a job that has already reached a terminal state.
            try:
                current_job = await jobs.get_by_id(
                    parsed_job_id,
                    parsed_user_id,
                )

                if (
                    current_job is not None
                    and JobStatus(current_job.status)
                    not in {JobStatus.COMPLETED, JobStatus.FAILED}
                ):
                    await jobs.update_status(
                        parsed_job_id,
                        parsed_user_id,
                        status=JobStatus.FAILED,
                        error=str(exc)[:1000],
                    )

            except Exception:
                logger.exception(
                    "Unable to record an early indexing failure."
                )

        raise

    finally:
        if heartbeat_task is not None:
            stop_event.set()

            try:
                await heartbeat_task
            except Exception:
                logger.exception(
                    "Lease heartbeat failed during final cleanup."
                )

        if qdrant_client is not None:
            try:
                await qdrant_client.close()
            except Exception:
                logger.exception(
                    "Unable to close the worker Qdrant connection."
                )

        await database.close()

async def _is_snapshot_active(
    repositories: RepositoryRepository,
    snapshots: IndexingSnapshotRepository,
    repository_id: ObjectId,
    scan_id: ObjectId,
    user_id: ObjectId,
) -> bool:
    """Verify activation using the persisted repository and snapshot state."""

    repository = await repositories.get_by_id(
        repository_id,
        user_id,
    )

    snapshot = await snapshots.get_by_id(
        scan_id,
        user_id,
    )

    return bool(
        repository is not None
        and snapshot is not None
        and repository.active_scan_id == scan_id
        and snapshot.repository_id == repository_id
        and snapshot.status == SnapshotStatus.READY
    )


async def _complete_job_or_verify(
    jobs: IndexingJobRepository,
    job_id: ObjectId,
    user_id: ObjectId,
):
    """Complete a job or verify that MongoDB already completed it."""

    current_job = await jobs.get_by_id(job_id, user_id)

    if current_job is None:
        raise RuntimeError("Indexing job could not be retrieved.")

    current_status = JobStatus(current_job.status)

    if current_status == JobStatus.COMPLETED:
        return current_job

    if current_status != JobStatus.RUNNING:
        raise RuntimeError(
            f"Cannot complete job in state: {current_status.value}."
        )

    try:
        completed_job = await jobs.update_status(
            job_id,
            user_id,
            status=JobStatus.COMPLETED,
        )
    except Exception:
        logger.exception(
            "Job completion update returned an exception; "
            "checking persisted job state."
        )
        completed_job = None

    if completed_job is not None:
        return completed_job

    # The update response may have been lost after MongoDB committed it.
    refreshed_job = await jobs.get_by_id(job_id, user_id)

    if (
        refreshed_job is not None
        and JobStatus(refreshed_job.status) == JobStatus.COMPLETED
    ):
        return refreshed_job

    raise RuntimeError(
        "Job completion could not be confirmed in MongoDB."
    )

@celery_app.task(
    bind=True,
    name="repomind.index_repository",
)

def index_repository(self, job_id: str, user_id: str) -> dict:
    """Execute the complete repository indexing pipeline."""

    return asyncio.run(
        _index_repository(job_id, user_id)
    )
