from types import SimpleNamespace

import pytest
from qdrant_client.http import models

from app.core.config import settings
from app.services.vector_store_service import (
    CodeChunk,
    VectorStoreError,
    VectorStoreService,
)

pytestmark = pytest.mark.unit


class FakeQdrantClient:
    def __init__(self, collection_exists=False, vectors=None):
        self.collection_exists = collection_exists
        self.vectors = vectors
        self.created_collection = None
        self.payload_indexes = []
        self.upsert_calls = []
        self.query_call = None
        self.scroll_calls = []
        self.scroll_pages = []

    async def get_collections(self):
        collections = []
        if self.collection_exists:
            collections.append(
                SimpleNamespace(name=settings.qdrant_collection)
            )
        return SimpleNamespace(collections=collections)

    async def create_collection(self, collection_name, vectors_config):
        self.created_collection = {
            "collection_name": collection_name,
            "vectors_config": vectors_config,
        }
        self.collection_exists = True
        self.vectors = vectors_config

    async def get_collection(self, collection_name):
        return SimpleNamespace(
            config=SimpleNamespace(
                params=SimpleNamespace(vectors=self.vectors)
            )
        )

    async def create_payload_index(self, **kwargs):
        self.payload_indexes.append(kwargs)

    async def upsert(self, **kwargs):
        self.upsert_calls.append(kwargs)

    async def query_points(self, **kwargs):
        self.query_call = kwargs
        return SimpleNamespace(
            points=[
                SimpleNamespace(
                    score=0.93,
                    payload={
                        "repository_id": "repo-1",
                        "user_id": "user-1",
                        "scan_id": "scan-1",
                        "file_path": "src/main.py",
                        "content": "def calculate(): pass",
                    },
                )
            ]
        )

    async def scroll(self, **kwargs):
        self.scroll_calls.append(kwargs)

        if not self.scroll_pages:
            return [], None

        return self.scroll_pages.pop(0)


@pytest.fixture
def vector_settings(monkeypatch):
    monkeypatch.setattr(settings, "qdrant_collection", "repomind_test")
    monkeypatch.setattr(settings, "embedding_dimension", 3)


def make_chunk(
    *,
    content="def calculate():\n    return 42",
    start_line=1,
    end_line=2,
    chunk_index=0,
    file_version_id="file-version-1",
    symbol_id="symbol-1",
):
    return CodeChunk(
        content=content,
        file_path="src/main.py",
        language="python",
        file_version_id=file_version_id,
        start_line=start_line,
        end_line=end_line,
        chunk_index=chunk_index,
        symbol_id=symbol_id,
        symbol_kind="function" if symbol_id else None,
        qualified_name="calculate" if symbol_id else None,
    )


def make_service(client):
    return VectorStoreService(client)


async def test_ensure_collection_creates_correct_schema_and_indexes(
    vector_settings,
):
    client = FakeQdrantClient()
    service = make_service(client)

    await service.ensure_collection()

    assert client.created_collection is not None
    assert client.created_collection["collection_name"] == "repomind_test"

    vectors = client.created_collection["vectors_config"]
    assert isinstance(vectors, models.VectorParams)
    assert vectors.size == 3
    assert vectors.distance == models.Distance.COSINE

    indexed_fields = {
        item["field_name"] for item in client.payload_indexes
    }

    assert indexed_fields == set(service.PAYLOAD_INDEX_FIELDS)
    assert len(client.payload_indexes) == len(service.PAYLOAD_INDEX_FIELDS)


async def test_ensure_collection_reuses_existing_compatible_collection(
    vector_settings,
):
    client = FakeQdrantClient(
        collection_exists=True,
        vectors=models.VectorParams(
            size=3,
            distance=models.Distance.COSINE,
        ),
    )

    service = make_service(client)
    await service.ensure_collection()

    assert client.created_collection is None
    assert len(client.payload_indexes) == len(service.PAYLOAD_INDEX_FIELDS)


@pytest.mark.parametrize(
    "vectors",
    [
        models.VectorParams(
            size=2,
            distance=models.Distance.COSINE,
        ),
        models.VectorParams(
            size=3,
            distance=models.Distance.DOT,
        ),
        {
            "named_vector": models.VectorParams(
                size=3,
                distance=models.Distance.COSINE,
            )
        },
    ],
)
async def test_ensure_collection_rejects_incompatible_existing_schema(
    vector_settings,
    vectors,
):
    client = FakeQdrantClient(
        collection_exists=True,
        vectors=vectors,
    )

    with pytest.raises(VectorStoreError):
        await make_service(client).ensure_collection()

    assert client.created_collection is None


def test_point_id_is_deterministic_and_snapshot_specific(vector_settings):
    chunk = make_chunk()
    service = make_service(FakeQdrantClient())

    first = service._point_id("repo-1", "scan-1", chunk)
    repeated = service._point_id("repo-1", "scan-1", chunk)
    other_scan = service._point_id("repo-1", "scan-2", chunk)
    other_repo = service._point_id("repo-2", "scan-1", chunk)

    assert first == repeated
    assert first != other_scan
    assert first != other_repo


async def test_upsert_chunks_persists_vectors_and_source_metadata(
    vector_settings,
):
    client = FakeQdrantClient()
    service = make_service(client)
    chunk = make_chunk()

    inserted = await service.upsert_chunks(
        repository_id="repo-1",
        user_id="user-1",
        scan_id="scan-1",
        chunks=[chunk],
        embeddings=[[0.1, 0.2, 0.3]],
    )

    assert inserted == 1
    assert len(client.upsert_calls) == 1

    call = client.upsert_calls[0]
    assert call["collection_name"] == "repomind_test"
    assert call["wait"] is True

    point = call["points"][0]
    assert point.vector == [0.1, 0.2, 0.3]
    assert point.payload == {
        "repository_id": "repo-1",
        "user_id": "user-1",
        "scan_id": "scan-1",
        "file_version_id": "file-version-1",
        "symbol_id": "symbol-1",
        "file_path": "src/main.py",
        "language": "python",
        "symbol_kind": "function",
        "qualified_name": "calculate",
        "start_line": 1,
        "end_line": 2,
        "chunk_index": 0,
        "content": chunk.content,
    }


async def test_upsert_chunks_returns_zero_for_empty_input(vector_settings):
    client = FakeQdrantClient()
    service = make_service(client)

    inserted = await service.upsert_chunks(
        repository_id="repo-1",
        user_id="user-1",
        scan_id="scan-1",
        chunks=[],
        embeddings=[],
    )

    assert inserted == 0
    assert client.upsert_calls == []


async def test_upsert_chunks_rejects_mismatched_counts(vector_settings):
    service = make_service(FakeQdrantClient())

    with pytest.raises(ValueError, match="counts do not match"):
        await service.upsert_chunks(
            repository_id="repo-1",
            user_id="user-1",
            scan_id="scan-1",
            chunks=[make_chunk()],
            embeddings=[],
        )


@pytest.mark.parametrize(
    ("chunk", "vector", "error"),
    [
        (
            make_chunk(content="   "),
            [0.1, 0.2, 0.3],
            "empty source chunk",
        ),
        (
            make_chunk(start_line=0),
            [0.1, 0.2, 0.3],
            "Invalid source line range",
        ),
        (
            make_chunk(start_line=5, end_line=4),
            [0.1, 0.2, 0.3],
            "Invalid source line range",
        ),
        (
            make_chunk(),
            [0.1, 0.2],
            "Embedding dimension mismatch",
        ),
        (
            make_chunk(),
            [True, 0.2, 0.3],
            "Embedding contains invalid values",
        ),
        (
            make_chunk(),
            [float("nan"), 0.2, 0.3],
            "Embedding contains invalid values",
        ),
        (
            make_chunk(),
            [float("inf"), 0.2, 0.3],
            "Embedding contains invalid values",
        ),
        (
            make_chunk(),
            ["0.1", 0.2, 0.3],
            "Embedding contains invalid values",
        ),
    ],
)
async def test_upsert_chunks_rejects_invalid_chunk_or_vector(
    vector_settings,
    chunk,
    vector,
    error,
):
    client = FakeQdrantClient()
    service = make_service(client)

    with pytest.raises(ValueError, match=error):
        await service.upsert_chunks(
            repository_id="repo-1",
            user_id="user-1",
            scan_id="scan-1",
            chunks=[chunk],
            embeddings=[vector],
        )

    assert client.upsert_calls == []


async def test_upsert_chunks_splits_large_writes_into_batches(
    vector_settings,
):
    client = FakeQdrantClient()
    service = make_service(client)

    chunks = [
        make_chunk(
            chunk_index=index,
            file_version_id=f"file-{index}",
        )
        for index in range(65)
    ]
    embeddings = [[0.1, 0.2, 0.3] for _ in chunks]

    inserted = await service.upsert_chunks(
        repository_id="repo-1",
        user_id="user-1",
        scan_id="scan-1",
        chunks=chunks,
        embeddings=embeddings,
    )

    assert inserted == 65
    assert [len(call["points"]) for call in client.upsert_calls] == [64, 1]


async def test_search_returns_payload_and_enforces_all_scope_filters(
    vector_settings,
):
    client = FakeQdrantClient()
    service = make_service(client)

    results = await service.search(
        repository_id="repo-1",
        user_id="user-1",
        scan_id="scan-1",
        query_vector=[0.1, 0.2, 0.3],
        limit=6,
    )

    assert len(results) == 1
    assert results[0]["score"] == 0.93
    assert results[0]["payload"]["file_path"] == "src/main.py"

    call = client.query_call
    assert call["collection_name"] == "repomind_test"
    assert call["limit"] == 6
    assert call["with_payload"] is True
    assert call["with_vectors"] is False

    conditions = {
        condition.key: condition.match.value
        for condition in call["query_filter"].must
    }

    assert conditions == {
        "repository_id": "repo-1",
        "user_id": "user-1",
        "scan_id": "scan-1",
    }


@pytest.mark.parametrize(
    ("vector", "limit", "error"),
    [
        ([0.1, 0.2], 6, "dimension mismatch"),
        ([True, 0.2, 0.3], 6, "invalid values"),
        ([float("nan"), 0.2, 0.3], 6, "invalid values"),
        ([float("inf"), 0.2, 0.3], 6, "invalid values"),
        ([0.1, 0.2, 0.3], 0, "between 1 and 50"),
        ([0.1, 0.2, 0.3], 51, "between 1 and 50"),
    ],
)
async def test_search_rejects_invalid_query_parameters(
    vector_settings,
    vector,
    limit,
    error,
):
    client = FakeQdrantClient()
    service = make_service(client)

    with pytest.raises(ValueError, match=error):
        await service.search(
            repository_id="repo-1",
            user_id="user-1",
            scan_id="scan-1",
            query_vector=vector,
            limit=limit,
        )

    assert client.query_call is None


async def test_scroll_symbol_chunks_preserves_namespace_and_paginates(
    vector_settings,
):
    client = FakeQdrantClient()
    service = make_service(client)

    first_payload = {
        "repository_id": "repo-1",
        "user_id": "user-1",
        "scan_id": "scan-1",
        "symbol_id": "symbol-1",
        "file_version_id": "file-1",
        "file_path": "src/main.py",
        "chunk_index": 1,
        "start_line": 21,
        "end_line": 30,
        "content": "return 42",
    }

    second_payload = {
        **first_payload,
        "chunk_index": 0,
        "start_line": 10,
        "end_line": 20,
        "content": "def calculate():",
    }

    client.scroll_pages = [
        (
            [SimpleNamespace(id="point-1", payload=first_payload)],
            "next-page",
        ),
        (
            [SimpleNamespace(id="point-2", payload=second_payload)],
            None,
        ),
    ]

    results = await service.scroll_symbol_chunks(
        repository_id="repo-1",
        user_id="user-1",
        scan_id="scan-1",
        symbol_ids=["symbol-1"],
        limit=10,
    )

    assert len(results) == 2
    assert [item["point_id"] for item in results] == [
        "point-2",
        "point-1",
    ]
    assert [item["payload"]["chunk_index"] for item in results] == [
        0,
        1,
    ]

    assert len(client.scroll_calls) == 2

    conditions = {
        condition.key: condition.match
        for condition in client.scroll_calls[0]["scroll_filter"].must
    }

    assert conditions["repository_id"].value == "repo-1"
    assert conditions["user_id"].value == "user-1"
    assert conditions["scan_id"].value == "scan-1"
    assert conditions["symbol_id"].any == ["symbol-1"]

    assert client.scroll_calls[0]["with_payload"] is True
    assert client.scroll_calls[0]["with_vectors"] is False
    assert client.scroll_calls[1]["offset"] == "next-page"


async def test_scroll_symbol_chunks_returns_empty_for_no_symbols(
    vector_settings,
):
    client = FakeQdrantClient()
    service = make_service(client)

    results = await service.scroll_symbol_chunks(
        repository_id="repo-1",
        user_id="user-1",
        scan_id="scan-1",
        symbol_ids=[],
    )

    assert results == []
    assert client.scroll_calls == []


@pytest.mark.parametrize(
    ("symbol_ids", "limit", "error"),
    [
        (["symbol-1"], 0, "between 1 and 128"),
        (["symbol-1"], 129, "between 1 and 128"),
        ([""], 10, "non-empty strings"),
        ([f"symbol-{index}" for index in range(33)], 10, "At most 32 symbols"),
    ],
)
async def test_scroll_symbol_chunks_rejects_invalid_parameters(
    vector_settings,
    symbol_ids,
    limit,
    error,
):
    client = FakeQdrantClient()
    service = make_service(client)

    with pytest.raises(ValueError, match=error):
        await service.scroll_symbol_chunks(
            repository_id="repo-1",
            user_id="user-1",
            scan_id="scan-1",
            symbol_ids=symbol_ids,
            limit=limit,
        )

    assert client.scroll_calls == []


async def test_scroll_symbol_chunks_discards_mismatched_namespace_payloads(
    vector_settings,
):
    client = FakeQdrantClient()
    service = make_service(client)

    payload = {
        "repository_id": "repo-other",
        "user_id": "user-1",
        "scan_id": "scan-1",
        "symbol_id": "symbol-1",
        "content": "must not be returned",
    }

    client.scroll_pages = [
        ([SimpleNamespace(id="bad-point", payload=payload)], None),
    ]

    results = await service.scroll_symbol_chunks(
        repository_id="repo-1",
        user_id="user-1",
        scan_id="scan-1",
        symbol_ids=["symbol-1"],
    )

    assert results == []
