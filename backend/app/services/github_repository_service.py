
import httpx
from bson import ObjectId

from app.repositories.github_credential_repository import (
    GitHubCredentialRepository,
)


class GitHubAPIError(Exception):
    """Raised when a GitHub API operation fails."""


class GitHubRepositoryService:
    API_URL = "https://api.github.com"
    PER_PAGE = 100

    def __init__(self, database):
        self.credentials = GitHubCredentialRepository(database)

    async def list_repositories(
        self,
        user_id: ObjectId,
    ) -> list[dict]:
        """Fetch all accessible repositories for an authenticated user."""

        access_token = await self.credentials.get_access_token(user_id)

        if not access_token:
            raise GitHubAPIError(
                "GitHub account is not connected."
            )

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RepoMind",
        }

        repositories = []
        page = 1

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                while True:
                    response = await client.get(
                        f"{self.API_URL}/user/repos",
                        headers=headers,
                        params={
                            "visibility": "all",
                            "affiliation": "owner,collaborator,organization_member",
                            "sort": "updated",
                            "direction": "desc",
                            "per_page": self.PER_PAGE,
                            "page": page,
                        },
                    )

                    if response.status_code == 401:
                        raise GitHubAPIError(
                            "GitHub access token is invalid or expired."
                        )

                    if response.status_code == 403:
                        raise GitHubAPIError(
                            "GitHub API access was denied or rate limited."
                        )

                    response.raise_for_status()

                    batch = response.json()

                    if not isinstance(batch, list):
                        raise GitHubAPIError(
                            "GitHub returned an invalid repository response."
                        )

                    repositories.extend(batch)

                    if len(batch) < self.PER_PAGE:
                        break

                    page += 1

        except httpx.HTTPStatusError as exc:
            raise GitHubAPIError(
                f"GitHub API returned HTTP {exc.response.status_code}."
            ) from exc

        except httpx.RequestError as exc:
            raise GitHubAPIError(
                "Unable to communicate with GitHub."
            ) from exc

        return repositories


    async def get_repository(
        self,
        user_id: ObjectId,
        github_repo_id: int,
    ) -> dict:
        """Fetch one repository accessible to the authenticated user."""

        access_token = await self.credentials.get_access_token(user_id)

        if not access_token:
            raise GitHubAPIError(
                "GitHub account is not connected."
            )

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RepoMind",
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.API_URL}/repositories/{github_repo_id}",
                    headers=headers,
                )

                if response.status_code == 401:
                    raise GitHubAPIError(
                        "GitHub access token is invalid or expired."
                    )

                if response.status_code == 403:
                    raise GitHubAPIError(
                        "GitHub API access was denied or rate limited."
                    )

                if response.status_code == 404:
                    raise GitHubAPIError(
                        "Repository was not found or is not accessible."
                    )

                response.raise_for_status()

                repository = response.json()

                if not isinstance(repository, dict):
                    raise GitHubAPIError(
                        "GitHub returned an invalid repository response."
                    )

                if repository.get("id") != github_repo_id:
                    raise GitHubAPIError(
                        "GitHub returned an unexpected repository."
                    )

                return repository

        except httpx.HTTPStatusError as exc:
            raise GitHubAPIError(
                f"GitHub API returned HTTP {exc.response.status_code}."
            ) from exc

        except httpx.RequestError as exc:
            raise GitHubAPIError(
                "Unable to communicate with GitHub."
            ) from exc
