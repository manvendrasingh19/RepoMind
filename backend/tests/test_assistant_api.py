from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.v1 import assistant as assistant_api
from app.models.conversation import ConversationModel
from app.models.message import (
    MessageCitation,
    MessageModel,
    MessageRole,
)
from app.schemas.assistant import (
    AssistantChatResponse,
    AssistantCitationResponse,
)
from app.services.assistant_service import AssistantServiceError
from app.services.ollama_client import OllamaError


def make_conversation(user_id, repository_id):
    return ConversationModel(
        user_id=user_id,
        repository_id=repository_id,
        title="Explain the repository",
    )


def make_message(conversation_id):
    citation = MessageCitation(
        file_id=ObjectId(),
        file_path="app/services/calculator.py",
        start_line=10,
        end_line=15,
        symbol_id=ObjectId(),
        qualified_name="Calculator.calculate",
        relevance_score=0.95,
    )

    return MessageModel(
        conversation_id=conversation_id,
        role=MessageRole.ASSISTANT,
        content="The calculator implementation is in this file.",
        citations=[citation],
    )


@pytest.fixture
def api_context(monkeypatch):
    user_id = ObjectId()
    other_user_id = ObjectId()
    repository_id = ObjectId()

    repository = SimpleNamespace(
        id=repository_id,
        user_id=user_id,
    )

    conversation = make_conversation(user_id, repository_id)
    message = make_message(conversation.id)

    citation_response = AssistantCitationResponse(
        file_id=str(ObjectId()),
        file_path="app/services/calculator.py",
        start_line=10,
        end_line=15,
        symbol_id=str(ObjectId()),
        qualified_name="Calculator.calculate",
        relevance_score=0.95,
    )

    chat_result = AssistantChatResponse(
        conversation_id=str(conversation.id),
        user_message_id=str(ObjectId()),
        assistant_message_id=str(ObjectId()),
        answer="The calculator implementation is in app/services/calculator.py [1].",
        citations=[citation_response],
        model="test-chat-model",
        retrieved_chunks=1,
    )

    state = {
        "session_user_id": user_id,
        "repository": repository,
        "conversation": conversation,
        "conversations": [conversation],
        "messages": [message],
        "chat_result": chat_result,
        "chat_error": None,
        "chat_calls": [],
        "repository_lookup_calls": [],
        "conversation_list_args": None,
        "conversation_lookup_args": None,
        "message_list_args": None,
    }

    class FakeSessionService:
        def __init__(self, redis):
            self.redis = redis

        async def get_user_id(self, session_token):
            if session_token != "valid-session":
                return None
            return state["session_user_id"]

    class FakeRepositoryRepository:
        def __init__(self, database):
            self.database = database

        async def get_by_id(self, requested_id, requested_user_id):
            state["repository_lookup_calls"].append(
                (requested_id, requested_user_id)
            )

            candidate = state["repository"]

            if candidate is None:
                return None

            if candidate.id != requested_id:
                return None

            if candidate.user_id != requested_user_id:
                return None

            return candidate

    class FakeConversationRepository:
        def __init__(self, database):
            self.database = database

        async def list_by_user(
            self,
            user_id,
            repository_id,
            skip,
            limit,
        ):
            state["conversation_list_args"] = {
                "user_id": user_id,
                "repository_id": repository_id,
                "skip": skip,
                "limit": limit,
            }
            return state["conversations"]

        async def get_by_id(self, conversation_id, user_id):
            state["conversation_lookup_args"] = (
                conversation_id,
                user_id,
            )

            candidate = state["conversation"]

            if candidate is None:
                return None

            if candidate.id != conversation_id:
                return None

            if candidate.user_id != user_id:
                return None

            return candidate

    class FakeMessageRepository:
        def __init__(self, database):
            self.database = database

        async def list_by_conversation(
            self,
            conversation_id,
            user_id,
            skip,
            limit,
        ):
            state["message_list_args"] = {
                "conversation_id": conversation_id,
                "user_id": user_id,
                "skip": skip,
                "limit": limit,
            }
            return state["messages"]

    class FakeAssistantService:
        def __init__(self, database, qdrant_client):
            self.database = database
            self.qdrant_client = qdrant_client

        async def chat(
            self,
            repository,
            user_id,
            message,
            conversation_id=None,
        ):
            state["chat_calls"].append({
                "repository": repository,
                "user_id": user_id,
                "message": message,
                "conversation_id": conversation_id,
            })

            if state["chat_error"] is not None:
                raise state["chat_error"]

            return state["chat_result"]

    monkeypatch.setattr(
        assistant_api,
        "SessionService",
        FakeSessionService,
    )
    monkeypatch.setattr(
        assistant_api,
        "RepositoryRepository",
        FakeRepositoryRepository,
    )
    monkeypatch.setattr(
        assistant_api,
        "ConversationRepository",
        FakeConversationRepository,
    )
    monkeypatch.setattr(
        assistant_api,
        "MessageRepository",
        FakeMessageRepository,
    )
    monkeypatch.setattr(
        assistant_api,
        "AssistantService",
        FakeAssistantService,
    )

    app = FastAPI()
    app.include_router(
        assistant_api.router,
        prefix="/api/v1",
    )

    # ASGITransport does not run the application's lifespan automatically.
    # These stand-ins let us exercise the real routes without infrastructure.
    app.state.mongodb = object()
    app.state.redis = object()
    app.state.qdrant = object()

    return {
        "app": app,
        "state": state,
        "user_id": user_id,
        "other_user_id": other_user_id,
        "repository_id": repository_id,
        "conversation_id": conversation.id,
        "valid_cookie": {
            assistant_api.settings.session_cookie_name: "valid-session"
        },
    }


async def send_request(
    ctx,
    method,
    path,
    *,
    authenticated=True,
    **kwargs,
):
    request_cookies = kwargs.pop("cookies", None)

    if authenticated and request_cookies is None:
        request_cookies = ctx["valid_cookie"]

    transport = ASGITransport(app=ctx["app"])

    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        cookies=request_cookies,
    ) as client:
        return await client.request(method, path, **kwargs)


def repository_path(ctx):
    return (
        f"/api/v1/repositories/{ctx['repository_id']}/assistant"
    )


# ---------------------------------------------------------------------------
# Authentication and repository authorization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_assistant_rejects_missing_session_cookie(api_context):
    response = await send_request(
        api_context,
        "GET",
        f"{repository_path(api_context)}/conversations",
        authenticated=False,
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Authentication required."
    assert api_context["state"]["repository_lookup_calls"] == []


@pytest.mark.asyncio
async def test_assistant_rejects_invalid_session(api_context):
    response = await send_request(
        api_context,
        "GET",
        f"{repository_path(api_context)}/conversations",
        cookies={
            assistant_api.settings.session_cookie_name: "invalid-session"
        },
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Session is invalid or expired."


@pytest.mark.asyncio
async def test_assistant_rejects_invalid_repository_id(api_context):
    response = await send_request(
        api_context,
        "GET",
        "/api/v1/repositories/not-an-object-id/assistant/conversations",
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid repository ID."
    assert api_context["state"]["repository_lookup_calls"] == []


@pytest.mark.asyncio
async def test_assistant_rejects_repository_not_owned_by_user(api_context):
    api_context["state"]["repository"].user_id = (
        api_context["other_user_id"]
    )

    response = await send_request(
        api_context,
        "GET",
        f"{repository_path(api_context)}/conversations",
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Repository not found."


# ---------------------------------------------------------------------------
# Chat endpoint
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chat_endpoint_returns_assistant_response(api_context):
    response = await send_request(
        api_context,
        "POST",
        f"{repository_path(api_context)}/chat",
        json={
            "message": "  Explain the calculator implementation.  ",
        },
    )

    assert response.status_code == 200

    body = response.json()

    assert body["answer"] == (
        "The calculator implementation is in app/services/calculator.py [1]."
    )
    assert body["model"] == "test-chat-model"
    assert body["retrieved_chunks"] == 1
    assert len(body["citations"]) == 1

    citation = body["citations"][0]
    assert citation["file_path"] == "app/services/calculator.py"
    assert citation["start_line"] == 10
    assert citation["end_line"] == 15

    calls = api_context["state"]["chat_calls"]
    assert len(calls) == 1
    assert calls[0]["message"] == "Explain the calculator implementation."
    assert calls[0]["user_id"] == api_context["user_id"]
    assert calls[0]["repository"].id == api_context["repository_id"]
    assert calls[0]["conversation_id"] is None


@pytest.mark.asyncio
async def test_chat_endpoint_rejects_whitespace_only_message(api_context):
    response = await send_request(
        api_context,
        "POST",
        f"{repository_path(api_context)}/chat",
        json={"message": "     "},
    )

    assert response.status_code == 422
    assert api_context["state"]["chat_calls"] == []


@pytest.mark.asyncio
async def test_chat_endpoint_rejects_invalid_conversation_id(api_context):
    response = await send_request(
        api_context,
        "POST",
        f"{repository_path(api_context)}/chat",
        json={
            "message": "Explain this function.",
            "conversation_id": "invalid-id",
        },
    )

    assert response.status_code == 422
    assert api_context["state"]["chat_calls"] == []


@pytest.mark.asyncio
async def test_chat_endpoint_maps_assistant_service_error_to_409(api_context):
    api_context["state"]["chat_error"] = AssistantServiceError(
        "The active semantic index is unavailable."
    )

    response = await send_request(
        api_context,
        "POST",
        f"{repository_path(api_context)}/chat",
        json={"message": "Explain the repository."},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "The active semantic index is unavailable."
    )


@pytest.mark.asyncio
async def test_chat_endpoint_maps_ollama_error_to_503(api_context):
    api_context["state"]["chat_error"] = OllamaError(
        "Internal Ollama connection details"
    )

    response = await send_request(
        api_context,
        "POST",
        f"{repository_path(api_context)}/chat",
        json={"message": "Explain the repository."},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The local AI model is currently unavailable."
    )


@pytest.mark.asyncio
async def test_chat_endpoint_maps_unexpected_error_to_503(api_context):
    api_context["state"]["chat_error"] = RuntimeError(
        "Sensitive internal error"
    )

    response = await send_request(
        api_context,
        "POST",
        f"{repository_path(api_context)}/chat",
        json={"message": "Explain the repository."},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "The repository assistant is temporarily unavailable."
    )
    assert "Sensitive internal error" not in response.text


# ---------------------------------------------------------------------------
# Conversation listing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_conversations_returns_repository_conversations(api_context):
    response = await send_request(
        api_context,
        "GET",
        f"{repository_path(api_context)}/conversations",
        params={"skip": 2, "limit": 7},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1

    item = response.json()[0]
    assert item["id"] == str(api_context["conversation_id"])
    assert item["repository_id"] == str(api_context["repository_id"])
    assert item["title"] == "Explain the repository"

    args = api_context["state"]["conversation_list_args"]
    assert args["user_id"] == api_context["user_id"]
    assert args["repository_id"] == api_context["repository_id"]
    assert args["skip"] == 2
    assert args["limit"] == 7


@pytest.mark.asyncio
async def test_list_conversations_rejects_invalid_pagination(api_context):
    response = await send_request(
        api_context,
        "GET",
        f"{repository_path(api_context)}/conversations",
        params={"skip": -1, "limit": 20},
    )

    assert response.status_code == 422
    assert api_context["state"]["conversation_list_args"] is None


@pytest.mark.asyncio
async def test_list_conversations_rejects_limit_above_100(api_context):
    response = await send_request(
        api_context,
        "GET",
        f"{repository_path(api_context)}/conversations",
        params={"limit": 101},
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Conversation messages
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_messages_endpoint_rejects_invalid_conversation_id(api_context):
    response = await send_request(
        api_context,
        "GET",
        f"{repository_path(api_context)}/conversations/invalid-id/messages",
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid conversation ID."


@pytest.mark.asyncio
async def test_messages_endpoint_returns_404_for_missing_conversation(
    api_context,
):
    api_context["state"]["conversation"] = None

    response = await send_request(
        api_context,
        "GET",
        (
            f"{repository_path(api_context)}/conversations/"
            f"{ObjectId()}/messages"
        ),
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found."


@pytest.mark.asyncio
async def test_messages_endpoint_hides_conversation_from_another_repository(
    api_context,
):
    api_context["state"]["conversation"] = make_conversation(
        api_context["user_id"],
        ObjectId(),
    )

    conversation_id = api_context["state"]["conversation"].id

    response = await send_request(
        api_context,
        "GET",
        (
            f"{repository_path(api_context)}/conversations/"
            f"{conversation_id}/messages"
        ),
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found."
    assert api_context["state"]["message_list_args"] is None


@pytest.mark.asyncio
async def test_messages_endpoint_returns_messages_and_citations(api_context):
    response = await send_request(
        api_context,
        "GET",
        (
            f"{repository_path(api_context)}/conversations/"
            f"{api_context['conversation_id']}/messages"
        ),
        params={"skip": 1, "limit": 25},
    )

    assert response.status_code == 200
    assert len(response.json()) == 1

    item = response.json()[0]
    assert item["conversation_id"] == str(api_context["conversation_id"])
    assert item["role"] == "assistant"
    assert item["content"] == (
        "The calculator implementation is in this file."
    )

    assert len(item["citations"]) == 1
    citation = item["citations"][0]

    assert citation["file_path"] == "app/services/calculator.py"
    assert citation["start_line"] == 10
    assert citation["end_line"] == 15
    assert citation["qualified_name"] == "Calculator.calculate"

    args = api_context["state"]["message_list_args"]
    assert args["conversation_id"] == api_context["conversation_id"]
    assert args["user_id"] == api_context["user_id"]
    assert args["skip"] == 1
    assert args["limit"] == 25


@pytest.mark.asyncio
async def test_messages_endpoint_rejects_invalid_pagination(api_context):
    response = await send_request(
        api_context,
        "GET",
        (
            f"{repository_path(api_context)}/conversations/"
            f"{api_context['conversation_id']}/messages"
        ),
        params={"skip": 0, "limit": 101},
    )

    assert response.status_code == 422
    assert api_context["state"]["message_list_args"] is None
