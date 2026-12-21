from types import SimpleNamespace

import pytest
from bson import ObjectId

import app.services.repository_embedding_service as embedding_module
from app.services.repository_embedding_service import RepositoryEmbeddingService
from app.services.vector_store_service import CodeChunk

pytestmark = pytest.mark.unit


class FakeOllama:
    def __init__(self, fail_on_embed_call=None):
        self.fail_on_embed_call = fail_on_embed_call
        self.embed_calls = []
        self.closed = False

    async def embed(self, texts):
        self.embed_calls.append(list(texts))

        if len(self.embed_calls) == self.fail_on_embed_call:
            raise RuntimeError("Ollama embedding unavailable")

        return [[0.1, 0.2, 0.3] for _ in texts]

    async def aclose(self):
        self.closed = True


class FakeChunker:
    def __init__(self, chunks=None, error=None):
        self.chunks = chunks or []
        self.error = error
        self.calls = []

    def build_chunks(self, **kwargs):
        self.calls.append(kwargs)

        if self.error:
            raise self.error

        return self.chunks


class FakeVectors:
    def __init__(self, upsert_results=None, ensure_error=None):
        self.upsert_results = list(upsert_results or [])
        self.ensure_error = ensure_error
        self.ensure_calls = 0
        self.upsert_calls = []

    async def ensure_collection(self):
        self.ensure_calls += 1

        if self.ensure_error:
            raise self.ensure_error

    async def upsert_chunks(self, **kwargs):
        self.upsert_calls.append(kwargs)

        if self.upsert_results:
            return self.upsert_results.pop(0)

        return len(kwargs["chunks"])


class FakeIndexes:
    def __init__(
        self,
        progress_results=None,
        complete_result=True,
        start_error=None,
    ):
        self.progress_results = list(progress_results or [])
        self.complete_result = complete_result
        self.start_error = start_error

        self.start_calls = []
        self.progress_calls = []
        self.complete_calls = []
        self.failed_calls = []

    async def start_indexing(self, **kwargs):
        self.start_calls.append(kwargs)

        if self.start_error:
            raise self.start_error

    async def update_progress(self, **kwargs):
        self.progress_calls.append(kwargs)

        if self.progress_results:
            return self.progress_results.pop(0)

        return True

    async def mark_completed(self, **kwargs):
        self.complete_calls.append(kwargs)

        if kwargs["indexed_chunks"] != kwargs["total_chunks"]:
            raise ValueError("Embedding indexing is incomplete.")

        return self.complete_result

    async def mark_failed(self, **kwargs):
        self.failed_calls.append(kwargs)
        return True


def make_chunks(count):
    return [
        CodeChunk(
            content=f"def function_{index}(): return {index}",
            file_path=f"src/file_{index}.py",
            language="python",
            file_version_id=f"file-version-{index}",
            start_line=1,
            end_line=1,
            chunk_index=index,
        )
        for index in range(count)
    ]


def make_service(
    monkeypatch,
    chunks=None,
    chunker_error=None,
    progress_results=None,
    complete_result=True,
    start_error=None,
    embed_failure=None,
    upsert_results=None,
    ensure_error=None,
):
    repository_id = ObjectId()
    scan_id = ObjectId()
    user_id = ObjectId()

    ollama = FakeOllama(fail_on_embed_call=embed_failure)
    indexes = FakeIndexes(
        progress_results=progress_results,
        complete_result=complete_result,
        start_error=start_error,
    )
    chunker = FakeChunker(
        chunks=chunks,
        error=chunker_error,
    )
    vectors = FakeVectors(
        upsert_results=upsert_results,
        ensure_error=ensure_error,
    )

    monkeypatch.setattr(
        embedding_module,
        "OllamaClient",
        lambda: ollama,
    )

    service = RepositoryEmbeddingService.__new__(
        RepositoryEmbeddingService
    )
    service.indexes = indexes
    service.chunker = chunker
    service.vectors = vectors

    scan = SimpleNamespace(repository_id=repository_id)
    registration = SimpleNamespace()
    symbols = []

    arguments = {
        "scan": scan,
        "registration": registration,
        "symbols": symbols,
        "scan_id": scan_id,
        "user_id": user_id,
    }

    return (
        service,
        arguments,
        ollama,
        indexes,
        chunker,
        vectors,
    )


async def run_indexing(service, arguments):
    return await service.index_snapshot(**arguments)


async def test_successful_indexing_processes_bounded_batches(monkeypatch):
    chunks = make_chunks(17)

    (
        service,
        arguments,
        ollama,
        indexes,
        chunker,
        vectors,
    ) = make_service(monkeypatch, chunks=chunks)

    result = await run_indexing(service, arguments)

    assert result == {
        "status": "completed",
        "total_chunks": 17,
        "indexed_chunks": 17,
    }

    assert len(chunker.calls) == 1
    assert vectors.ensure_calls == 1

    assert [len(batch) for batch in ollama.embed_calls] == [8, 8, 1]
    assert [
        len(call["chunks"]) for call in vectors.upsert_calls
    ] == [8, 8, 1]

    assert [
        call["indexed_chunks"] for call in indexes.progress_calls
    ] == [0, 8, 16, 17]

    assert len(indexes.start_calls) == 1
    assert len(indexes.complete_calls) == 1
    assert indexes.failed_calls == []
    assert ollama.closed is True


async def test_empty_chunk_set_completes_with_zero_counts(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        chunker,
        vectors,
    ) = make_service(monkeypatch, chunks=[])

    result = await run_indexing(service, arguments)

    assert result == {
        "status": "completed",
        "total_chunks": 0,
        "indexed_chunks": 0,
    }

    assert len(chunker.calls) == 1
    assert vectors.ensure_calls == 1
    assert ollama.embed_calls == []
    assert vectors.upsert_calls == []
    assert indexes.progress_calls[0]["total_chunks"] == 0
    assert indexes.complete_calls[0]["total_chunks"] == 0
    assert ollama.closed is True


async def test_start_indexing_failure_is_recorded(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        chunker,
        _vectors,
    ) = make_service(
        monkeypatch,
        chunks=make_chunks(3),
        start_error=RuntimeError("Mongo unavailable"),
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert "Mongo unavailable" in result["error"]
    assert result["total_chunks"] == 0
    assert result["indexed_chunks"] == 0

    assert len(indexes.failed_calls) == 1
    assert chunker.calls == []
    assert ollama.embed_calls == []
    assert ollama.closed is True


async def test_chunk_build_failure_is_recorded(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        _chunker,
        vectors,
    ) = make_service(
        monkeypatch,
        chunker_error=ValueError("Invalid source range"),
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert "Invalid source range" in result["error"]

    assert vectors.ensure_calls == 0
    assert ollama.embed_calls == []
    assert len(indexes.failed_calls) == 1
    assert ollama.closed is True


async def test_embedding_failure_preserves_partial_progress(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        _chunker,
        vectors,
    ) = make_service(
        monkeypatch,
        chunks=make_chunks(17),
        embed_failure=2,
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert result["total_chunks"] == 17
    assert result["indexed_chunks"] == 8
    assert "Ollama embedding unavailable" in result["error"]

    assert [len(batch) for batch in ollama.embed_calls] == [8, 8]
    assert [len(call["chunks"]) for call in vectors.upsert_calls] == [8]

    assert indexes.progress_calls[-1]["indexed_chunks"] == 8
    assert indexes.complete_calls == []
    assert len(indexes.failed_calls) == 1
    assert ollama.closed is True


async def test_initial_progress_failure_stops_embedding(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        _chunker,
        vectors,
    ) = make_service(
        monkeypatch,
        chunks=make_chunks(5),
        progress_results=[False],
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert "Unable to initialize embedding progress" in result["error"]

    assert len(indexes.progress_calls) == 1
    assert ollama.embed_calls == []
    assert vectors.upsert_calls == []
    assert len(indexes.failed_calls) == 1
    assert ollama.closed is True


async def test_progress_failure_after_upsert_records_indexed_count(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        _chunker,
        vectors,
    ) = make_service(
        monkeypatch,
        chunks=make_chunks(17),
        progress_results=[True, False],
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert result["total_chunks"] == 17
    assert result["indexed_chunks"] == 8
    assert "Unable to persist embedding progress" in result["error"]

    assert len(vectors.upsert_calls) == 1
    assert len(indexes.failed_calls) == 1
    assert indexes.complete_calls == []
    assert ollama.closed is True


async def test_failed_completion_confirmation_is_recorded(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        _chunker,
        _vectors,
    ) = make_service(
        monkeypatch,
        chunks=make_chunks(2),
        complete_result=False,
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert "Unable to confirm embedding-index completion" in result["error"]

    assert len(indexes.complete_calls) == 1
    assert len(indexes.failed_calls) == 1
    assert result["indexed_chunks"] == 2
    assert ollama.closed is True


async def test_partial_upsert_cannot_be_marked_completed(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        _chunker,
        _vectors,
    ) = make_service(
        monkeypatch,
        chunks=make_chunks(4),
        upsert_results=[3],
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert result["total_chunks"] == 4
    assert result["indexed_chunks"] == 3
    assert "incomplete" in result["error"]

    assert len(indexes.complete_calls) == 1
    assert len(indexes.failed_calls) == 1
    assert ollama.closed is True


async def test_collection_setup_failure_is_recorded(monkeypatch):
    (
        service,
        arguments,
        ollama,
        indexes,
        _chunker,
        vectors,
    ) = make_service(
        monkeypatch,
        chunks=make_chunks(2),
        ensure_error=RuntimeError("Qdrant unavailable"),
    )

    result = await run_indexing(service, arguments)

    assert result["status"] == "failed"
    assert "Qdrant unavailable" in result["error"]
    assert vectors.ensure_calls == 1
    assert ollama.embed_calls == []
    assert len(indexes.failed_calls) == 1
    assert ollama.closed is True
