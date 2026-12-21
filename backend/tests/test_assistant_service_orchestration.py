from types import SimpleNamespace

import pytest
from bson import ObjectId

import app.services.assistant_service as assistant_module
from app.models.message import MessageRole
from app.services.assistant_service import (
    AssistantService,
    AssistantServiceError,
)

pytestmark = pytest.mark.unit


class FakeCollection:
    def __init__(self, result=None):
        self.result = result
        self.find_one_calls = []

    async def find_one(self, query):
        self.find_one_calls.append(query)
        return self.result


class FakeDatabase:
    def __init__(self, snapshot, embedding_record):
        self.collections = {
            "indexing_snapshots": FakeCollection(snapshot),
            "embedding_indexes": FakeCollection(embedding_record),
        }

    def __getitem__(self, name):
        return self.collections[name]


class FakeOllama:
    def __init__(self, embed_error=None, chat_error=None, answer=None):
        self.embed_error = embed_error
        self.chat_error = chat_error
        self.answer = answer or "The function calculates the result [1]."

        self.embed_calls = []
        self.chat_calls = []
        self.closed = False

    async def embed(self, texts):
        self.embed_calls.append(texts)

        if self.embed_error:
            raise self.embed_error

        return [[0.1, 0.2, 0.3]]

    async def chat(self, messages, temperature=0.2):
        self.chat_calls.append({
            "messages": messages,
            "temperature": temperature,
        })

        if self.chat_error:
            raise self.chat_error

        return self.answer

    async def aclose(self):
        self.closed = True


class FakeVectorStore:
    def __init__(
        self,
        results=None,
        symbol_chunks=None,
        scroll_error=None,
    ):
        self.results = results or []
        self.symbol_chunks = symbol_chunks or {}
        self.scroll_error = scroll_error
        self.search_calls = []
        self.scroll_calls = []

    async def search(self, **kwargs):
        self.search_calls.append(kwargs)
        return self.results

    async def scroll_symbol_chunks(self, **kwargs):
        self.scroll_calls.append(kwargs)

        if self.scroll_error:
            raise self.scroll_error

        chunks = []
        for symbol_id in kwargs["symbol_ids"]:
            chunks.extend(self.symbol_chunks.get(symbol_id, []))

        return chunks[:kwargs["limit"]]


class FakeDependencies:
    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error
        self.calls = []

    async def list_calls_from_symbols(self, **kwargs):
        self.calls.append(kwargs)

        if self.error:
            raise self.error

        return self.results


class FakeConversations:
    def __init__(self, existing=None):
        self.existing = existing
        self.get_calls = []
        self.created = []
        self.title_updates = []
        self.delete_calls = []

    async def get_by_id(self, conversation_id, user_id):
        self.get_calls.append((conversation_id, user_id))
        return self.existing

    async def create(self, conversation):
        self.created.append(conversation)
        return SimpleNamespace(id=conversation.id)

    async def update_title(self, conversation_id, user_id, title):
        self.title_updates.append({
            "conversation_id": conversation_id,
            "user_id": user_id,
            "title": title,
        })

    async def delete(self, conversation_id, user_id):
        self.delete_calls.append((conversation_id, user_id))
        return True


class FakeMessages:
    def __init__(self, history=None, fail_role=None):
        self.history = history or []
        self.fail_role = fail_role
        self.history_calls = []
        self.created = []
        self.delete_calls = []

    async def list_recent_by_conversation(
        self,
        conversation_id,
        user_id,
        limit,
    ):
        self.history_calls.append({
            "conversation_id": conversation_id,
            "user_id": user_id,
            "limit": limit,
        })
        return self.history

    async def create(self, message, user_id):
        role = str(message.role)

        if role == self.fail_role:
            raise RuntimeError(f"Simulated {role} message persistence failure")

        self.created.append({
            "message": message,
            "user_id": user_id,
        })

        return SimpleNamespace(id=message.id)

    async def delete(self, message_id, conversation_id, user_id):
        self.delete_calls.append(
            (message_id, conversation_id, user_id)
        )

        previous_count = len(self.created)
        self.created = [
            item
            for item in self.created
            if item["message"].id != message_id
        ]

        return len(self.created) < previous_count


def make_source_result(
    *,
    file_id=None,
    symbol_id=None,
    content="def calculate(value):\n    return value * 2",
    start_line=10,
    end_line=11,
    score=0.95,
):
    return {
        "score": score,
        "payload": {
            "file_version_id": str(file_id or ObjectId()),
            "symbol_id": str(symbol_id or ObjectId()),
            "file_path": "app/services/calculator.py",
            "start_line": start_line,
            "end_line": end_line,
            "qualified_name": "Calculator.calculate",
            "language": "python",
            "content": content,
        },
    }


def make_service(
    monkeypatch,
    *,
    active_scan=True,
    snapshot_marker="default",
    embedding_marker="default",
    retrieved=None,
    existing_conversation=None,
    history=None,
    embed_error=None,
    chat_error=None,
    answer=None,
    fail_role=None,
    symbol_chunks=None,
    call_edges=None,
    scroll_error=None,
    dependency_error=None,
):
    repository_id = ObjectId()
    scan_id = ObjectId()
    user_id = ObjectId()

    snapshot = (
        {"commit_sha": "test-commit"}
        if snapshot_marker == "default"
        else snapshot_marker
    )

    embedding_record = (
        {
            "total_chunks": 1,
            "indexed_chunks": 1,
        }
        if embedding_marker == "default"
        else embedding_marker
    )

    database = FakeDatabase(snapshot, embedding_record)

    ollama = FakeOllama(
        embed_error=embed_error,
        chat_error=chat_error,
        answer=answer,
    )

    ollama_factory_calls = []

    def ollama_factory(llm_model=None):
        ollama_factory_calls.append(llm_model)
        return ollama

    monkeypatch.setattr(
        assistant_module,
        "OllamaClient",
        ollama_factory,
    )

    conversations = FakeConversations(existing_conversation)
    messages = FakeMessages(history, fail_role=fail_role)

    if retrieved is None:
        retrieved = [make_source_result()]

    vectors = FakeVectorStore(
        retrieved,
        symbol_chunks=symbol_chunks,
        scroll_error=scroll_error,
    )
    dependencies = FakeDependencies(
        results=call_edges,
        error=dependency_error,
    )

    service = AssistantService.__new__(AssistantService)
    service.database = database
    service.conversations = conversations
    service.messages = messages
    service.vectors = vectors
    service.dependencies = dependencies
    service.llm_model = "test-chat-model"

    repository = SimpleNamespace(
        id=repository_id,
        active_scan_id=scan_id if active_scan else None,
        full_name="owner/demo",
        description="Test repository",
    )

    return {
        "service": service,
        "database": database,
        "repository": repository,
        "repository_id": repository_id,
        "scan_id": scan_id,
        "user_id": user_id,
        "ollama": ollama,
        "ollama_factory_calls": ollama_factory_calls,
        "conversations": conversations,
        "messages": messages,
        "vectors": vectors,
        "dependencies": dependencies,
    }


async def test_new_conversation_completes_full_assistant_workflow(monkeypatch):
    ctx = make_service(monkeypatch)

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="How does the calculator work?",
    )

    assert response.answer == "The function calculates the result [1]."
    assert response.model == "test-chat-model"
    assert response.retrieved_chunks == 1
    assert len(response.citations) == 1

    citation = response.citations[0]
    assert citation.file_path == "app/services/calculator.py"
    assert citation.start_line == 10
    assert citation.end_line == 11

    assert len(ctx["ollama"].embed_calls) == 1
    assert ctx["ollama"].embed_calls[0] == [
        "How does the calculator work?"
    ]

    assert len(ctx["vectors"].search_calls) == 1
    search_call = ctx["vectors"].search_calls[0]

    assert search_call["repository_id"] == str(ctx["repository_id"])
    assert search_call["user_id"] == str(ctx["user_id"])
    assert search_call["scan_id"] == str(ctx["scan_id"])
    assert search_call["limit"] == AssistantService.RETRIEVAL_LIMIT

    assert len(ctx["ollama"].chat_calls) == 1

    chat_messages = ctx["ollama"].chat_calls[0]["messages"]
    assert chat_messages[0]["role"] == "system"
    assert "owner/demo" not in chat_messages[0]["content"]

    user_prompt = chat_messages[-1]["content"]
    assert "owner/demo" in user_prompt
    assert "UNTRUSTED REPOSITORY CONTEXT" in user_prompt

    assert len(ctx["conversations"].created) == 1
    conversation = ctx["conversations"].created[0]

    assert conversation.user_id == ctx["user_id"]
    assert conversation.repository_id == ctx["repository_id"]
    assert conversation.title == "How does the calculator work?"

    assert [str(item["message"].role) for item in ctx["messages"].created] == [
        "user",
        "assistant",
    ]

    assistant_message = ctx["messages"].created[1]["message"]
    assert len(assistant_message.citations) == 1

    assert len(ctx["conversations"].title_updates) == 0
    assert ctx["ollama"].closed is True


async def test_existing_conversation_includes_history_in_order(monkeypatch):
    ctx = make_service(monkeypatch)

    conversation_id = ObjectId()
    ctx["conversations"].existing = SimpleNamespace(
        id=conversation_id,
        repository_id=ctx["repository_id"],
    )

    ctx["messages"].history = [
        SimpleNamespace(role=MessageRole.USER, content="Earlier question"),
        SimpleNamespace(role=MessageRole.ASSISTANT, content="Earlier answer"),
        SimpleNamespace(role=MessageRole.SYSTEM, content="Stored system message"),
    ]

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="Tell me more.",
        conversation_id=conversation_id,
    )

    assert response.conversation_id == str(conversation_id)
    assert len(ctx["conversations"].created) == 0
    assert len(ctx["conversations"].title_updates) == 0

    assert len(ctx["messages"].history_calls) == 1
    assert ctx["messages"].history_calls[0]["limit"] == (
        AssistantService.HISTORY_LIMIT
    )

    chat_messages = ctx["ollama"].chat_calls[0]["messages"]

    assert [item["role"] for item in chat_messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]

    assert chat_messages[1]["content"] == "Earlier question"
    assert chat_messages[2]["content"] == "Earlier answer"
    assert "Tell me more." in chat_messages[3]["content"]

    assert ctx["ollama"].closed is True


async def test_zero_chunk_completed_index_returns_no_evidence_answer(monkeypatch):
    ctx = make_service(
        monkeypatch,
        embedding_marker={
            "total_chunks": 0,
            "indexed_chunks": 0,
        },
        retrieved=[],
    )

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="Where is authentication implemented?",
    )

    assert response.answer == AssistantService.NO_EVIDENCE_RESPONSE
    assert response.retrieved_chunks == 0
    assert response.citations == []

    assert len(ctx["ollama"].embed_calls) == 1
    assert ctx["ollama"].chat_calls == []

    assert len(ctx["messages"].created) == 2
    assert ctx["messages"].created[1]["message"].content == (
        AssistantService.NO_EVIDENCE_RESPONSE
    )

    assert ctx["ollama"].closed is True


async def test_invalid_retrieved_source_is_not_used_as_context(monkeypatch):
    invalid_result = make_source_result(start_line=0, end_line=1)

    ctx = make_service(
        monkeypatch,
        retrieved=[invalid_result],
    )

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="Explain the calculator.",
    )

    assert response.answer == AssistantService.NO_EVIDENCE_RESPONSE
    assert response.retrieved_chunks == 0
    assert response.citations == []
    assert ctx["ollama"].chat_calls == []
    assert ctx["ollama"].closed is True


async def test_chat_rejects_repository_without_active_snapshot(monkeypatch):
    ctx = make_service(monkeypatch, active_scan=False)

    with pytest.raises(AssistantServiceError, match="not been indexed"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
        )

    assert ctx["ollama_factory_calls"] == []
    assert ctx["vectors"].search_calls == []


async def test_chat_rejects_unavailable_active_snapshot(monkeypatch):
    ctx = make_service(monkeypatch, snapshot_marker=None)

    with pytest.raises(AssistantServiceError, match="snapshot is unavailable"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
        )

    assert ctx["ollama_factory_calls"] == []


async def test_chat_rejects_missing_embedding_index(monkeypatch):
    ctx = make_service(monkeypatch, embedding_marker=None)

    with pytest.raises(AssistantServiceError, match="semantic index is not ready"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
        )

    assert ctx["ollama_factory_calls"] == []


@pytest.mark.parametrize(
    "record",
    [
        {"total_chunks": 5, "indexed_chunks": 4},
        {"total_chunks": -1, "indexed_chunks": -1},
        {"total_chunks": True, "indexed_chunks": True},
        {},
    ],
)
async def test_chat_rejects_invalid_embedding_counts(monkeypatch, record):
    ctx = make_service(monkeypatch, embedding_marker=record)

    with pytest.raises(AssistantServiceError, match="semantic index is incomplete"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
        )

    assert ctx["ollama_factory_calls"] == []


async def test_chat_rejects_conversation_from_another_repository(monkeypatch):
    ctx = make_service(monkeypatch)

    conversation_id = ObjectId()
    ctx["conversations"].existing = SimpleNamespace(
        id=conversation_id,
        repository_id=ObjectId(),
    )

    with pytest.raises(
        AssistantServiceError,
        match="does not belong to this repository",
    ):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
            conversation_id=conversation_id,
        )

    assert ctx["ollama"].embed_calls == []
    assert ctx["vectors"].search_calls == []
    assert ctx["messages"].created == []
    assert ctx["ollama"].closed is True


async def test_chat_rejects_conversation_unavailable_to_user(monkeypatch):
    ctx = make_service(monkeypatch)

    conversation_id = ObjectId()
    ctx["conversations"].existing = None

    with pytest.raises(AssistantServiceError):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
            conversation_id=conversation_id,
        )

    assert ctx["ollama"].embed_calls == []
    assert ctx["messages"].created == []
    assert ctx["ollama"].closed is True


async def test_embedding_failure_does_not_persist_messages(monkeypatch):
    ctx = make_service(
        monkeypatch,
        embed_error=RuntimeError("Simulated embedding failure"),
    )

    with pytest.raises(RuntimeError, match="embedding failure"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
        )

    assert ctx["vectors"].search_calls == []
    assert ctx["conversations"].created == []
    assert ctx["messages"].created == []
    assert ctx["ollama"].closed is True


async def test_generation_failure_does_not_create_new_conversation(monkeypatch):
    ctx = make_service(
        monkeypatch,
        chat_error=RuntimeError("Simulated generation failure"),
    )

    with pytest.raises(RuntimeError, match="generation failure"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
        )

    assert len(ctx["ollama"].embed_calls) == 1
    assert len(ctx["vectors"].search_calls) == 1
    assert ctx["conversations"].created == []
    assert ctx["messages"].created == []
    assert ctx["ollama"].closed is True


async def test_invalid_citation_id_is_not_returned_or_persisted(monkeypatch):
    result = make_source_result()
    result["payload"]["file_version_id"] = "invalid-file-id"

    ctx = make_service(
        monkeypatch,
        retrieved=[result],
        answer="The function doubles the value [1].",
    )

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="Explain the calculator.",
    )

    assert response.retrieved_chunks == 1
    assert response.citations == []

    assistant_message = ctx["messages"].created[1]["message"]
    assert assistant_message.citations == []
    assert ctx["ollama"].closed is True


async def test_new_conversation_is_cleaned_up_after_assistant_write_failure(
    monkeypatch,
):
    ctx = make_service(
        monkeypatch,
        fail_role=MessageRole.ASSISTANT.value,
    )

    with pytest.raises(RuntimeError, match="assistant message persistence"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
        )

    # The user message was written first, but compensation removes it and
    # deletes the newly created conversation.
    assert len(ctx["conversations"].created) == 1
    assert len(ctx["conversations"].delete_calls) == 1
    assert ctx["messages"].created == []
    assert len(ctx["messages"].delete_calls) == 2
    assert ctx["ollama"].closed is True


async def test_existing_conversation_removes_partial_exchange_on_failure(
    monkeypatch,
):
    ctx = make_service(
        monkeypatch,
        fail_role=MessageRole.ASSISTANT.value,
    )

    conversation_id = ObjectId()
    ctx["conversations"].existing = SimpleNamespace(
        id=conversation_id,
        repository_id=ctx["repository_id"],
    )

    with pytest.raises(RuntimeError, match="assistant message persistence"):
        await ctx["service"].chat(
            repository=ctx["repository"],
            user_id=ctx["user_id"],
            message="Explain the repository.",
            conversation_id=conversation_id,
        )

    assert ctx["conversations"].created == []
    assert ctx["conversations"].delete_calls == []
    assert ctx["messages"].created == []
    assert len(ctx["messages"].delete_calls) == 2
    assert ctx["ollama"].closed is True


async def test_chat_expands_symbol_chunks_and_direct_callees(monkeypatch):
    seed_symbol_id = ObjectId()
    callee_symbol_id = ObjectId()

    seed_file_id = ObjectId()
    callee_file_id = ObjectId()

    semantic_hit = make_source_result(
        file_id=seed_file_id,
        symbol_id=seed_symbol_id,
        content="def calculate(value):",
        start_line=10,
        end_line=10,
        score=0.91,
    )
    semantic_hit["payload"]["chunk_index"] = 0

    duplicate_seed_chunk = {
        "score": None,
        "payload": {
            **semantic_hit["payload"],
        },
    }

    remaining_seed_chunk = {
        "score": None,
        "payload": {
            **semantic_hit["payload"],
            "chunk_index": 1,
            "start_line": 11,
            "end_line": 12,
            "content": "    return normalize(value)",
        },
    }

    callee_chunk = {
        "score": None,
        "payload": {
            "repository_id": "not-used-by-fake",
            "user_id": "not-used-by-fake",
            "scan_id": "not-used-by-fake",
            "file_version_id": str(callee_file_id),
            "symbol_id": str(callee_symbol_id),
            "file_path": "app/services/helpers.py",
            "start_line": 4,
            "end_line": 6,
            "chunk_index": 0,
            "qualified_name": "Helpers.normalize",
            "language": "python",
            "content": "def normalize(value):\n    return value.strip()",
        },
    }

    edge = SimpleNamespace(
        source_symbol_version_id=seed_symbol_id,
        target_symbol_version_id=callee_symbol_id,
        relation="calls",
    )

    ctx = make_service(
        monkeypatch,
        retrieved=[semantic_hit],
        symbol_chunks={
            str(seed_symbol_id): [
                duplicate_seed_chunk,
                remaining_seed_chunk,
            ],
            str(callee_symbol_id): [callee_chunk],
        },
        call_edges=[edge],
        answer=(
            "The entry function delegates to a helper [1]. "
            "The remaining implementation is shown in [2]. "
            "The helper implementation is shown in [3]."
        ),
    )

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="Explain how calculate works.",
    )

    assert response.retrieved_chunks == 3
    assert len(response.citations) == 3

    assert [item.file_path for item in response.citations] == [
        "app/services/calculator.py",
        "app/services/calculator.py",
        "app/services/helpers.py",
    ]

    assert response.citations[0].relevance_score == 0.91
    assert response.citations[1].relevance_score is None
    assert response.citations[2].relevance_score is None

    assert len(ctx["vectors"].scroll_calls) == 2
    assert ctx["vectors"].scroll_calls[0]["symbol_ids"] == [
        str(seed_symbol_id)
    ]
    assert ctx["vectors"].scroll_calls[1]["symbol_ids"] == [
        str(callee_symbol_id)
    ]

    assert len(ctx["dependencies"].calls) == 1
    dependency_call = ctx["dependencies"].calls[0]

    assert dependency_call["source_symbol_ids"] == [seed_symbol_id]
    assert dependency_call["repository_id"] == ctx["repository_id"]
    assert dependency_call["scan_id"] == ctx["scan_id"]
    assert dependency_call["user_id"] == ctx["user_id"]

    user_prompt = ctx["ollama"].chat_calls[0]["messages"][-1]["content"]
    assert "same symbol: Calculator.calculate" in user_prompt
    assert "CALLS from: Calculator.calculate" in user_prompt


async def test_chat_keeps_semantic_hits_when_symbol_expansion_fails(
    monkeypatch,
):
    ctx = make_service(
        monkeypatch,
        scroll_error=RuntimeError("Simulated Qdrant scroll failure"),
    )

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="Explain the calculator.",
    )

    assert response.retrieved_chunks == 1
    assert len(response.citations) == 1
    assert len(ctx["vectors"].search_calls) == 1
    assert len(ctx["vectors"].scroll_calls) == 1
    assert len(ctx["dependencies"].calls) == 1
    assert len(ctx["ollama"].chat_calls) == 1
    assert ctx["ollama"].closed is True


async def test_chat_keeps_semantic_hits_when_dependency_expansion_fails(
    monkeypatch,
):
    ctx = make_service(
        monkeypatch,
        dependency_error=RuntimeError("Simulated MongoDB lookup failure"),
    )

    response = await ctx["service"].chat(
        repository=ctx["repository"],
        user_id=ctx["user_id"],
        message="Explain the calculator.",
    )

    assert response.retrieved_chunks == 1
    assert len(response.citations) == 1
    assert len(ctx["vectors"].search_calls) == 1
    assert len(ctx["dependencies"].calls) == 1
    assert len(ctx["ollama"].chat_calls) == 1
    assert ctx["ollama"].closed is True
