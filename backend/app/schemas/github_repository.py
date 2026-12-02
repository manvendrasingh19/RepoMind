
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class GitHubRepositoryOwner(BaseModel):
    login: str
    avatar_url: str | None = None
    html_url: str | None = None

    model_config = ConfigDict(extra="ignore")


class GitHubRepositoryResponse(BaseModel):
    id: int
    name: str
    full_name: str
    description: str | None = None

    private: bool
    html_url: str

    language: str | None = None
    default_branch: str

    stargazers_count: int = 0
    forks_count: int = 0

    updated_at: datetime | None = None

    owner: GitHubRepositoryOwner

    model_config = ConfigDict(extra="ignore")
