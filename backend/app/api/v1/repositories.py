import asyncio
import logging

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from app.core.config import settings
from app.models.indexing_job import IndexingJobModel, JobStatus
from app.models.repository import RepositoryModel
from app.repositories.indexing_job_repository import (
    IndexingJobRepository,
)
from app.repositories.repository_repository import RepositoryRepository
from app.schemas.architecture import ArchitectureGraphResponse
from app.schemas.dashboard import DashboardAnalyticsResponse
from app.schemas.github_repository import GitHubRepositoryResponse
from app.schemas.repository import (
    IndexingJobResponse,
    RepositoryConnectRequest,
)
from app.services.architecture_service import ArchitectureService
from app.services.dashboard_analytics_service import DashboardAnalyticsService
from app.services.github_repository_service import (
    GitHubAPIError,
    GitHubRepositoryService,
)
from app.services.repository_connection_service import (
    RepositoryConnectionService,
)
from app.services.session_service import SessionService
from app.workers.tasks import index_repository

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/repositories", tags=["Repositories"])

async def _require_authenticated_user(request: Request) -> ObjectId:
    """Resolve the authenticated user from the browser session."""

    session_token = request.cookies.get(settings.session_cookie_name)

    if not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    session_service = SessionService(request.app.state.redis)
    user_id = await session_service.get_user_id(session_token)

    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is invalid or expired.",
        )

    return user_id

@router.get(
    "",
    response_model=list[RepositoryModel],
    response_model_by_alias=False,
    summary="List connected repositories",
)
async def list_connected_repositories(request: Request):
    """List repositories connected to the authenticated user's workspace."""

    user_id = await _require_authenticated_user(request)

    repositories = RepositoryRepository(
        request.app.state.mongodb
    )

    return await repositories.list_by_user(
        user_id=user_id,
        skip=0,
        limit=100,
    )

@router.get(
    "/github",
    response_model=list[GitHubRepositoryResponse],
    summary="List GitHub repositories",
)

async def list_github_repositories(request: Request):
    session_token = request.cookies.get(settings.session_cookie_name)

    if not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    session_service = SessionService(request.app.state.redis)
    user_id = await session_service.get_user_id(session_token)

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is invalid or expired.",
        )

    repository_service = GitHubRepositoryService(
        request.app.state.mongodb
    )

    try:
        repositories = await repository_service.list_repositories(user_id)
    except GitHubAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return [
        GitHubRepositoryResponse.model_validate(repository)
        for repository in repositories
    ]


@router.post(
    "/connect",
    response_model=RepositoryModel,
    response_model_by_alias=False,
    status_code=status.HTTP_201_CREATED,
    summary="Connect a GitHub repository",
)
async def connect_repository(
    payload: RepositoryConnectRequest,
    request: Request,
    response: Response,
):
    session_token = request.cookies.get(settings.session_cookie_name)

    if not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    session_service = SessionService(request.app.state.redis)
    user_id = await session_service.get_user_id(session_token)

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is invalid or expired.",
        )

    connection_service = RepositoryConnectionService(
        request.app.state.mongodb
    )

    try:
        repository, is_new = await connection_service.connect_repository(
            user_id=user_id,
            github_repo_id=payload.github_repo_id,
        )
    except GitHubAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    if not is_new:
        response.status_code = status.HTTP_200_OK

    return repository



@router.get(
    "/analytics",
    response_model=DashboardAnalyticsResponse,
    summary="Get dashboard analytics",
)
async def get_dashboard_analytics(request: Request):
    """Return analytics based only on the user's active READY snapshots."""

    user_id = await _require_authenticated_user(request)

    analytics_service = DashboardAnalyticsService(
        request.app.state.mongodb
    )

    return await analytics_service.get_user_analytics(user_id)



@router.get(
    "/{repository_id}/architecture",
    response_model=ArchitectureGraphResponse,
    summary="Get repository architecture graph",
)
async def get_repository_architecture(
    repository_id: str,
    request: Request,
    max_nodes: int = Query(default=500, ge=1, le=2000),
    max_edges: int = Query(default=1500, ge=1, le=5000),
):
    """Return the architecture graph from the active READY snapshot."""

    user_id = await _require_authenticated_user(request)

    if not ObjectId.is_valid(repository_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid repository ID.",
        )

    repositories = RepositoryRepository(request.app.state.mongodb)
    repository = await repositories.get_by_id(
        ObjectId(repository_id),
        user_id,
    )

    if repository is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found.",
        )

    architecture_service = ArchitectureService(request.app.state.mongodb)

    return await architecture_service.get_repository_graph(
        repository=repository,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )

@router.post(
    "/{repository_id}/index",
    response_model=IndexingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue repository indexing",
)
async def start_repository_indexing(
    repository_id: str,
    request: Request,
):
    """Create an indexing job and dispatch it to Celery."""

    user_id = await _require_authenticated_user(request)

    if not ObjectId.is_valid(repository_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid repository ID.",
        )

    parsed_repository_id = ObjectId(repository_id)
    database = request.app.state.mongodb

    repositories = RepositoryRepository(database)
    jobs = IndexingJobRepository(database)

    repository = await repositories.get_by_id(
        parsed_repository_id,
        user_id,
    )

    if repository is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found.",
        )

    # Create the job before reserving the repository.
    job = IndexingJobModel(
        repository_id=parsed_repository_id,
        requested_by=user_id,
    )

    created_job = await jobs.create(job)

    # Atomically reserve the repository for this specific job.
    reserved = await repositories.queue_indexing(
        repository_id=parsed_repository_id,
        user_id=user_id,
        job_id=created_job.id,
    )

    if not reserved:
        await jobs.update_status(
            created_job.id,
            user_id,
            status=JobStatus.FAILED,
            error="Repository already has an indexing operation in progress.",
        )

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Repository is already queued or being indexed.",
        )

    # Dispatch without blocking FastAPI's event loop.
    try:
        await asyncio.to_thread(
            index_repository.apply_async,
            args=[str(created_job.id), str(user_id)],
        )

    except Exception as exc:
        logger.exception(
            "Failed to dispatch indexing job %s.",
            created_job.id,
        )

        # Only compensate while this job still owns the queued reservation.
        try:
            released = await repositories.fail_queued_indexing(
                repository_id=parsed_repository_id,
                user_id=user_id,
                job_id=created_job.id,
            )
        except Exception:
            logger.exception(
                "Unable to compensate for failed Celery dispatch."
            )
            released = False

        if released:
            try:
                await jobs.update_status(
                    created_job.id,
                    user_id,
                    status=JobStatus.FAILED,
                    error="Unable to dispatch the indexing task.",
                )
            except Exception:
                logger.exception(
                    "Unable to mark the undispatched job as failed."
                )

            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Unable to queue the indexing task.",
            ) from exc

        # The worker may have received the task despite a lost broker response.
        # Do not fail a job that has already started.
        try:
            current_job = await jobs.get_by_id(
                created_job.id,
                user_id,
            )

            if (
                current_job is not None
                and JobStatus(current_job.status)
                in {JobStatus.RUNNING, JobStatus.COMPLETED}
            ):
                return IndexingJobResponse.model_validate(current_job)

        except Exception:
            logger.exception(
                "Unable to reconcile the indexing job after dispatch failure."
            )

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Task dispatch could not be confirmed. "
                "Check the indexing job status before retrying."
            ),
        ) from exc

    return IndexingJobResponse.model_validate(created_job)

@router.get(
    "/{repository_id}/jobs",
    response_model=IndexingJobResponse | None,
    summary="Get latest repository indexing job",
)
async def get_latest_repository_indexing_job(
    repository_id: str,
    request: Request,
):
    """Retrieve the latest indexing job for an owned repository."""

    user_id = await _require_authenticated_user(request)

    if not ObjectId.is_valid(repository_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid repository ID.",
        )

    parsed_repository_id = ObjectId(repository_id)
    database = request.app.state.mongodb

    repositories = RepositoryRepository(database)
    repository = await repositories.get_by_id(
        parsed_repository_id,
        user_id,
    )

    if repository is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found.",
        )

    jobs = IndexingJobRepository(database)
    recent_jobs = await jobs.list_by_repository(
        repository_id=parsed_repository_id,
        user_id=user_id,
        skip=0,
        limit=1,
    )

    if not recent_jobs:
        return None

    return IndexingJobResponse.model_validate(recent_jobs[0])


@router.get(
    "/{repository_id}/jobs/{job_id}",
    response_model=IndexingJobResponse,
    summary="Get repository indexing job status",
)
async def get_repository_indexing_job(
    repository_id: str,
    job_id: str,
    request: Request,
):
    """Retrieve an indexing job belonging to the authenticated user."""

    user_id = await _require_authenticated_user(request)

    if not ObjectId.is_valid(repository_id) or not ObjectId.is_valid(job_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid repository or job ID.",
        )

    parsed_repository_id = ObjectId(repository_id)
    parsed_job_id = ObjectId(job_id)

    jobs = IndexingJobRepository(request.app.state.mongodb)

    job = await jobs.get_by_id(
        parsed_job_id,
        user_id,
    )

    if job is None or job.repository_id != parsed_repository_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Indexing job not found.",
        )

    return IndexingJobResponse.model_validate(job)