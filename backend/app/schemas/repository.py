from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.common import PyObjectId
from app.models.indexing_job import JobStatus


class RepositoryConnectRequest(BaseModel):
    github_repo_id: int = Field(gt=0)


class IndexingJobResponse(BaseModel):
    id: PyObjectId
    repository_id: PyObjectId

    status: JobStatus
    progress: int = Field(ge=0, le=100)

    error: str | None = None

    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime

    model_config = ConfigDict(
        from_attributes=True,
        arbitrary_types_allowed=True,
    )