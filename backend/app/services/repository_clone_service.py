
from pathlib import Path

from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.repositories.github_credential_repository import (
    GitHubCredentialRepository,
)
from app.repositories.repository_repository import RepositoryRepository
from app.services.git_clone_service import GitCloneService


class RepositoryCloneError(Exception):
    """Raised when repository cloning cannot be completed."""


class RepositoryCloneService:
    def __init__(self, database: AsyncDatabase):
        self.repositories = RepositoryRepository(database)
        self.credentials = GitHubCredentialRepository(database)
        self.git = GitCloneService()

    async def clone_repository(
        self,
        repository_id: ObjectId,
        user_id: ObjectId,
        attempt_id: str | None = None,
    ) -> Path:
        """Retrieve credentials and clone an owned GitHub repository."""

        repository = await self.repositories.get_by_id(
            repository_id,
            user_id,
        )

        if repository is None:
            raise RepositoryCloneError(
                "Repository does not exist or access is denied."
            )

        access_token = await self.credentials.get_access_token(user_id)

        if not access_token:
            raise RepositoryCloneError(
                "GitHub account is not connected."
            )

# New indexing attempts always receive an isolated clone.
        if attempt_id is not None:
            return await self.git.clone_repository(
               repository_id=repository.id,
                repository_url=repository.html_url,
                access_token=access_token,
                branch=repository.default_branch,
                attempt_id=attempt_id,
            )

        # Preserve the legacy shared-workspace behavior for existing callers.

        workspace = (
            self.git.workspace
            / str(repository.id)
            / "source"
        )

        if workspace.exists() or workspace.is_symlink():
            return await self.git.synchronize_repository(
                repository_id=repository.id,
                repository_url=repository.html_url,
                access_token=access_token,
                branch=repository.default_branch,
            )

        return await self.git.clone_repository(
            repository_id=repository.id,
            repository_url=repository.html_url,
            access_token=access_token,
            branch=repository.default_branch,
        )
