from pydantic import BaseModel, Field


class RepositoryConnectRequest(BaseModel):
    github_repo_id: int = Field(gt=0)