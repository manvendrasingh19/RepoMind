
from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.models.repository import RepositoryModel
from app.repositories.repository_repository import RepositoryRepository
from app.services.github_repository_service import GitHubRepositoryService


class RepositoryConnectionService:
    def __init__(self, database: AsyncDatabase):
        self.repositories = RepositoryRepository(database)
        self.github = GitHubRepositoryService(database)

    async def connect_repository(
        self,
        user_id: ObjectId,
        github_repo_id: int,
    ) -> tuple[RepositoryModel, bool]:
        """Verify and connect a GitHub repository.

        Returns:
            A tuple containing the repository and whether it was newly connected.
        """

        existing = await self.repositories.get_by_github_repo_id(
            github_repo_id,
            user_id,
        )

        if existing:
            return existing, False

        github_repo = await self.github.get_repository(
            user_id,
            github_repo_id,
        )

        owner_data = github_repo.get("owner") or {}

        repository = RepositoryModel(
            user_id=user_id,
            github_repo_id=github_repo["id"],
            full_name=github_repo["full_name"],
            description=github_repo.get("description"),
            owner=owner_data["login"],
            name=github_repo["name"],
            default_branch=github_repo.get("default_branch") or "main",
            is_private=github_repo["private"],
            html_url=github_repo["html_url"],
        )

        connected = await self.repositories.create(repository)

        return connected, True
