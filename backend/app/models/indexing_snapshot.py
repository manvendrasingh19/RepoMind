from datetime import UTC, datetime
from enum import StrEnum

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field

from app.models.common import PyObjectId


class SnapshotStatus(StrEnum):
    BUILDING = "building"
    READY = "ready"
    FAILED = "failed"


class IndexingSnapshotModel(BaseModel):
    id: PyObjectId = Field(
        default_factory=ObjectId,
        alias="_id",
    )

    repository_id: PyObjectId
    requested_by: PyObjectId
    job_id: PyObjectId | None = None
    attempt_id: str | None = None

    commit_sha: str

    status: SnapshotStatus = SnapshotStatus.BUILDING

    discovered_file_count: int = Field(default=0, ge=0)
    eligible_file_count: int = Field(default=0, ge=0)
    indexed_file_count: int = Field(default=0, ge=0)

    excluded_file_count: int = Field(default=0, ge=0)
    oversized_file_count: int = Field(default=0, ge=0)
    binary_file_count: int = Field(default=0, ge=0)

    error: str | None = None

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC)
    )

    completed_at: datetime | None = None

    model_config = ConfigDict(
        populate_by_name=True,
        arbitrary_types_allowed=True,
        use_enum_values=True,
    )