import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import pytest

from app.core.config import settings
from app.services.ollama_client import OllamaClient, OllamaError

pytestmark = pytest.mark.unit


@asynccontextmanager
async def _make_client(
    monkeypatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> AsyncIterator[OllamaClient]:
    monkeypatch.setattr(settings, "ollama_base_url", "http://ollama.test")
    monkeypatch.setattr(settings, "llm_model", "test-chat-model")
    monkeypatch.setattr(settings, "embedding_model", "test-embedding-model")
    monkeypatch.setattr(settings, "embedding_dimension", 3)
    monkeypatch.setattr(settings, "ollama_chat_timeout_seconds", 30)
    monkeypatch.setattr(settings, "ollama_num_ctx", 2048)
    monkeypatch.setattr(settings, "ollama_num_predict", 256)

    client = OllamaClient()

    await client._http.aclose()
    client._http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    )

    try:
        yield client
    finally:
        await client.aclose()


def _json_response(payload, status_code=200):
    return httpx.Response(
        status_code,
        content=json.dumps(payload, allow_nan=True).encode("utf-8"),
        headers={"content-type": "application/json"},
    )


async def test_embed_sends_correct_request_and_validates_vectors(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return _json_response({
            "embeddings": [
                [1, 0.2, -3],
                [0.4, 0.5, 0.6],
            ]
        })

    async with _make_client(monkeypatch, handler) as client:
        result = await client.embed(["first source", "second source"])

    assert len(requests) == 1
    assert requests[0].url.path == "/api/embed"

    body = json.loads(requests[0].content)
    assert body == {
        "model": "test-embedding-model",
        "input": ["first source", "second source"],
    }

    assert result == [
        [1.0, 0.2, -3.0],
        [0.4, 0.5, 0.6],
    ]


@pytest.mark.parametrize(
    "texts",
    [
        [],
        [" "],
        ["valid", " "],
        ["valid", 7],
    ],
)
async def test_embed_rejects_empty_or_invalid_inputs(monkeypatch, texts):
    def handler(request):
        pytest.fail("HTTP request must not be sent for invalid input.")

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(ValueError, match="At least one text|non-empty strings"):
            await client.embed(texts)


@pytest.mark.parametrize(
    ("payload", "expected_error"),
    [
        ({"embeddings": "not-a-list"}, "unexpected number"),
        ({"embeddings": []}, "unexpected number"),
        ({"embeddings": [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]},
         "unexpected number"),
        ({"embeddings": ["not-a-vector"]}, "not a vector"),
        ({"embeddings": [[0.1, 0.2]]}, "dimensions"),
        ({"embeddings": [[True, 0.2, 0.3]]}, "invalid values"),
        ({"embeddings": [[float("nan"), 0.2, 0.3]]}, "invalid values"),
        ({"embeddings": [[float("inf"), 0.2, 0.3]]}, "invalid values"),
        ({"embeddings": [["0.1", 0.2, 0.3]]}, "invalid values"),
    ],
)
async def test_embed_rejects_invalid_response_payloads(
    monkeypatch,
    payload,
    expected_error,
):
    def handler(request):
        return _json_response(payload)

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match=expected_error):
            await client.embed(["source code"])


async def test_embed_rejects_invalid_json(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            content=b"{invalid-json",
            headers={"content-type": "application/json"},
        )

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="invalid embedding JSON"):
            await client.embed(["source code"])


async def test_embed_rejects_non_object_top_level_json(monkeypatch):
    def handler(request):
        return _json_response([])

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="JSON object"):
            await client.embed(["source code"])


async def test_embed_converts_http_status_errors_to_ollama_error(monkeypatch):
    def handler(request):
        return httpx.Response(503, text="embedding service unavailable")

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="503"):
            await client.embed(["source code"])


async def test_embed_converts_connection_errors_to_ollama_error(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="Unable to reach Ollama"):
            await client.embed(["source code"])


async def test_chat_sends_correct_request_and_returns_trimmed_content(
    monkeypatch,
):
    requests = []

    def handler(request):
        requests.append(request)
        return _json_response({
            "message": {"content": "  The answer is 42.  "},
            "done": True,
        })

    messages = [
        {"role": "system", "content": "Follow source-grounding rules."},
        {"role": "user", "content": "Explain the function."},
    ]

    async with _make_client(monkeypatch, handler) as client:
        answer = await client.chat(messages, temperature=0.35)

    assert answer == "The answer is 42."
    assert len(requests) == 1
    assert requests[0].url.path == "/api/chat"

    body = json.loads(requests[0].content)
    assert body["model"] == "test-chat-model"
    assert body["messages"] == messages
    assert body["stream"] is False
    assert body["think"] is False
    assert body["keep_alive"] == "5m"
    assert body["options"] == {
        "temperature": 0.35,
        "num_ctx": 2048,
        "num_predict": 256,
    }


async def test_chat_rejects_empty_messages(monkeypatch):
    def handler(request):
        pytest.fail("HTTP request must not be sent for empty messages.")

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(ValueError, match="At least one chat message"):
            await client.chat([])


async def test_chat_rejects_unsupported_message_role(monkeypatch):
    def handler(request):
        pytest.fail("HTTP request must not be sent for an invalid role.")

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(ValueError, match="unsupported role"):
            await client.chat([
                {"role": "developer", "content": "Invalid role"}
            ])


async def test_chat_rejects_non_string_message_content(monkeypatch):
    def handler(request):
        pytest.fail("HTTP request must not be sent for invalid content.")

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(TypeError, match="must contain text"):
            await client.chat([
                {"role": "user", "content": 123}
            ])


@pytest.mark.parametrize(
    ("payload", "expected_error"),
    [
        ({}, "no final answer content"),
        ({"message": {}}, "no final answer content"),
        (
            {"message": {"content": "   "}, "done_reason": "length"},
            "done_reason=length",
        ),
        (
            {"message": {"content": 42}},
            "no final answer content",
        ),
        (
            {"message": None},
            "no final answer content",
        ),
    ],
)
async def test_chat_rejects_missing_or_invalid_answer_content(
    monkeypatch,
    payload,
    expected_error,
):
    def handler(request):
        return _json_response(payload)

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match=expected_error):
            await client.chat([
                {"role": "user", "content": "Explain this source."}
            ])


async def test_chat_rejects_invalid_json(monkeypatch):
    def handler(request):
        return httpx.Response(
            200,
            content=b"{invalid-json",
            headers={"content-type": "application/json"},
        )

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="invalid chat JSON"):
            await client.chat([
                {"role": "user", "content": "Hello"}
            ])


async def test_chat_rejects_non_object_top_level_json(monkeypatch):
    def handler(request):
        return _json_response([])

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="JSON object"):
            await client.chat([
                {"role": "user", "content": "Hello"}
            ])


async def test_chat_converts_http_status_errors_to_ollama_error(monkeypatch):
    def handler(request):
        return httpx.Response(500, text="model unavailable")

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="500"):
            await client.chat([
                {"role": "user", "content": "Hello"}
            ])


async def test_chat_converts_connection_errors_to_ollama_error(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    async with _make_client(monkeypatch, handler) as client:
        with pytest.raises(OllamaError, match="Unable to reach Ollama"):
            await client.chat([
                {"role": "user", "content": "Hello"}
            ])


async def test_aclose_closes_http_client(monkeypatch):
    def handler(request):
        return _json_response({
            "embeddings": [[0.1, 0.2, 0.3]]
        })

    async with _make_client(monkeypatch, handler) as client:
        await client.aclose()
        assert client._http.is_closed
