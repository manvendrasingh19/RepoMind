from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import PyObjectId
from app.models.message import MessageRole


class AssistantChatRequest(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    message: str = Field(min_length=1, max_length=12000)
    conversation_id: PyObjectId | None = None

    @field_validator("message")
    @classmethod
    def normalize_message(cls, value: str) -> str:
        normalized = value.strip()

        if not normalized:
            raise ValueError("Message cannot be empty.")

        return normalized


class AssistantCitationResponse(BaseModel):
    file_id: str
    file_path: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    symbol_id: str | None = None
    qualified_name: str | None = None
    relevance_score: float | None = None


class AssistantChatResponse(BaseModel):
    conversation_id: str
    user_message_id: str
    assistant_message_id: str
    answer: str
    citations: list[AssistantCitationResponse] = Field(default_factory=list)
    model: str
    retrieved_chunks: int = Field(ge=0)


class AssistantConversationResponse(BaseModel):
    id: str
    repository_id: str
    title: str
    created_at: datetime
    updated_at: datetime


class AssistantMessageResponse(BaseModel):
    id: str
    conversation_id: str
    role: MessageRole
    content: str
    citations: list[AssistantCitationResponse] = Field(default_factory=list)
    created_at: datetime
