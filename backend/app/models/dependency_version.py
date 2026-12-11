from datetime import UTC, datetime

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field

from app.models.common import PyObjectId
from app.models.dependency import DependencyType


class DependencyVersionModel(BaseModel):
    id: PyObjectId = Field(
        default_factory=ObjectId,
        alias="_id",
    )

    repository_id: PyObjectId
    scan_id: PyObjectId

    source_symbol_version_id: PyObjectId
    target_symbol_version_id: PyObjectId

    relation: DependencyType

    source_file_version_id: PyObjectId
    target_file_version_id: PyObjectId

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    model_config = ConfigDict(
        populate_by_name=True,
        arbitrary_types_allowed=True,
        use_enum_values=True,
    )