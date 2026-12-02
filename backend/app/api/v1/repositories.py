
from fastapi import APIRouter, HTTPException, Request, Response, status

from app.core.config import settings
from app.models.repository import RepositoryModel
from app.schemas.github_repository import GitHubRepositoryResponse
from app.schemas.repository import RepositoryConnectRequest
from app.services.github_repository_service import (
    GitHubAPIError,
    GitHubRepositoryService,
)
from app.services.repository_connection_service import (
    RepositoryConnectionService,
)
from app.services.session_service import SessionService

router = APIRouter(prefix="/repositories", tags=["Repositories"])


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
