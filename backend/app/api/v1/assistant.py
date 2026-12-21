import logging

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Query, Request, status

from app.core.config import settings
from app.models.message import MessageRole
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.repository_repository import RepositoryRepository
from app.schemas.assistant import (
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantCitationResponse,
    AssistantConversationResponse,
    AssistantMessageResponse,
)
from app.services.assistant_service import (
    AssistantService,
    AssistantServiceError,
)
from app.services.ollama_client import OllamaError
from app.services.session_service import SessionService

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/repositories/{repository_id}/assistant",
    tags=["AI Assistant"],
)


async def _require_authenticated_user(request: Request) -> ObjectId:
    session_token = request.cookies.get(settings.session_cookie_name)

    if not session_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    session_service = SessionService(request.app.state.redis)
    user_id = await session_service.get_user_id(session_token)

    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is invalid or expired.",
        )

    return user_id


async def _get_owned_repository(
    repository_id: str,
    request: Request,
    user_id: ObjectId,
):
    if not ObjectId.is_valid(repository_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid repository ID.",
        )

    repository = await RepositoryRepository(
        request.app.state.mongodb
    ).get_by_id(ObjectId(repository_id), user_id)

    if repository is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found.",
        )

    return repository


def _conversation_response(conversation) -> AssistantConversationResponse:
    return AssistantConversationResponse(
        id=str(conversation.id),
        repository_id=str(conversation.repository_id),
        title=conversation.title,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
    )


def _message_response(message) -> AssistantMessageResponse:
    citations = [
        AssistantCitationResponse(
            file_id=str(citation.file_id),
            file_path=citation.file_path,
            start_line=citation.start_line,
            end_line=citation.end_line,
            symbol_id=(
                str(citation.symbol_id)
                if citation.symbol_id is not None
                else None
            ),
            qualified_name=citation.qualified_name,
            relevance_score=citation.relevance_score,
        )
        for citation in message.citations
    ]

    return AssistantMessageResponse(
        id=str(message.id),
        conversation_id=str(message.conversation_id),
        role=MessageRole(message.role),
        content=message.content,
        citations=citations,
        created_at=message.created_at,
    )


@router.post(
    "/chat",
    response_model=AssistantChatResponse,
    summary="Ask a question about a repository",
)
async def chat_with_repository(
    repository_id: str,
    payload: AssistantChatRequest,
    request: Request,
):
    user_id = await _require_authenticated_user(request)

    repository = await _get_owned_repository(
        repository_id,
        request,
        user_id,
    )

    service = AssistantService(
        database=request.app.state.mongodb,
        qdrant_client=request.app.state.qdrant,
    )

    try:
        return await service.chat(
            repository=repository,
            user_id=user_id,
            message=payload.message,
            conversation_id=payload.conversation_id,
        )
    except AssistantServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except OllamaError as exc:
        logger.warning("Local Ollama request failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The local AI model is currently unavailable.",
        ) from exc
    except Exception as exc:
        logger.exception(
            "Repository assistant request failed for repository %s.",
            repository_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The repository assistant is temporarily unavailable.",
        ) from exc


@router.get(
    "/conversations",
    response_model=list[AssistantConversationResponse],
    summary="List repository assistant conversations",
)
async def list_repository_conversations(
    repository_id: str,
    request: Request,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
):
    user_id = await _require_authenticated_user(request)

    repository = await _get_owned_repository(
        repository_id,
        request,
        user_id,
    )

    conversations = await ConversationRepository(
        request.app.state.mongodb
    ).list_by_user(
        user_id=user_id,
        repository_id=repository.id,
        skip=skip,
        limit=limit,
    )

    return [
        _conversation_response(conversation)
        for conversation in conversations
    ]


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=list[AssistantMessageResponse],
    summary="Get repository assistant conversation messages",
)
async def get_repository_conversation_messages(
    repository_id: str,
    conversation_id: str,
    request: Request,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
):
    user_id = await _require_authenticated_user(request)

    repository = await _get_owned_repository(
        repository_id,
        request,
        user_id,
    )

    if not ObjectId.is_valid(conversation_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid conversation ID.",
        )

    database = request.app.state.mongodb
    conversation = await ConversationRepository(database).get_by_id(
        ObjectId(conversation_id),
        user_id,
    )

    if (
        conversation is None
        or conversation.repository_id != repository.id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    messages = await MessageRepository(database).list_by_conversation(
        conversation_id=conversation.id,
        user_id=user_id,
        skip=skip,
        limit=limit,
    )

    return [_message_response(message) for message in messages]
