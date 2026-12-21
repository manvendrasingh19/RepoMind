from uuid import uuid4

import pytest
import pytest_asyncio
from qdrant_client import AsyncQdrantClient
from qdrant_client.http import models

from app.core.config import settings
from app.services.vector_store_service import (
    CodeChunk,
    VectorStoreService,
)

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def qdrant_test_context():
    """Create and clean up one isolated Qdrant collection per test."""

    client = AsyncQdrantClient(
        url=settings.qdrant_url,
        timeout=5,
    )

    collection_name = f"repomind_it_{uuid4().hex}"

    service = VectorStoreService(client)

    # Use a small test dimension rather than the production embedding size.
    service.collection_name = collection_name
    service.dimension = 3

    connected = False

    try:
        await client.get_collections()
        connected = True

        yield {
            "client": client,
            "service": service,
            "collection_name": collection_name,
        }

    finally:
        try:
            if connected and await client.collection_exists(collection_name):
                await client.delete_collection(collection_name)
        finally:
            await client.close()


def make_chunk(
    *,
    file_path="src/calculator.py",
    file_version_id="version-1",
    symbol_id="symbol-1",
    chunk_index=0,
    content="def calculate():\n    return 42",
):
    return CodeChunk(
        content=content,
        file_path=file_path,
        language="python",
        file_version_id=file_version_id,
        start_line=1,
        end_line=2,
        chunk_index=chunk_index,
        symbol_id=symbol_id,
        symbol_kind="function",
        qualified_name="calculate",
        signature="def calculate()",
    )


# ---------------------------------------------------------------------------
# Collection creation and schema
# ---------------------------------------------------------------------------


async def test_ensure_collection_creates_real_collection_and_indexes(
    qdrant_test_context,
):
    service = qdrant_test_context["service"]
    client = qdrant_test_context["client"]
    collection_name = qdrant_test_context["collection_name"]

    await service.ensure_collection()

    assert await client.collection_exists(collection_name)

    info = await client.get_collection(collection_name)

    vectors = info.config.params.vectors

    assert isinstance(vectors, models.VectorParams)
    assert vectors.size == 3
    assert vectors.distance == models.Distance.COSINE

    indexed_fields = set(info.payload_schema or {})

    assert set(service.PAYLOAD_INDEX_FIELDS).issubset(indexed_fields)

    # Repeated initialization must be safe for an existing collection.
    await service.ensure_collection()

    assert await client.collection_exists(collection_name)


# ---------------------------------------------------------------------------
# Real point persistence and deterministic upserts
# ---------------------------------------------------------------------------


async def test_upsert_persists_vector_and_source_payload(
    qdrant_test_context,
):
    service = qdrant_test_context["service"]
    client = qdrant_test_context["client"]
    collection_name = qdrant_test_context["collection_name"]

    await service.ensure_collection()

    chunk = make_chunk()

    inserted = await service.upsert_chunks(
        repository_id="repo-alpha",
        user_id="user-alpha",
        scan_id="snapshot-alpha",
        chunks=[chunk],
        embeddings=[[1.0, 0.0, 0.0]],
    )

    assert inserted == 1

    points, next_offset = await client.scroll(
        collection_name=collection_name,
        limit=10,
        with_payload=True,
        with_vectors=True,
    )

    assert next_offset is None
    assert len(points) == 1

    point = points[0]

    expected_id = service._point_id(
        "repo-alpha",
        "snapshot-alpha",
        chunk,
    )

    assert point.id == expected_id
    assert point.vector == pytest.approx([1.0, 0.0, 0.0])

    assert point.payload == {
        "repository_id": "repo-alpha",
        "user_id": "user-alpha",
        "scan_id": "snapshot-alpha",
        "file_version_id": "version-1",
        "symbol_id": "symbol-1",
        "file_path": "src/calculator.py",
        "language": "python",
        "symbol_kind": "function",
        "qualified_name": "calculate",
        "start_line": 1,
        "end_line": 2,
        "chunk_index": 0,
        "content": chunk.content,
    }


async def test_upsert_retry_reuses_point_id_instead_of_duplicating(
    qdrant_test_context,
):
    service = qdrant_test_context["service"]
    client = qdrant_test_context["client"]
    collection_name = qdrant_test_context["collection_name"]

    await service.ensure_collection()

    chunk = make_chunk()

    first_id = service._point_id(
        "repo-alpha",
        "snapshot-alpha",
        chunk,
    )

    first_count = await service.upsert_chunks(
        repository_id="repo-alpha",
        user_id="user-alpha",
        scan_id="snapshot-alpha",
        chunks=[chunk],
        embeddings=[[1.0, 0.0, 0.0]],
    )

    retry_count = await service.upsert_chunks(
        repository_id="repo-alpha",
        user_id="user-alpha",
        scan_id="snapshot-alpha",
        chunks=[chunk],
        embeddings=[[0.0, 1.0, 0.0]],
    )

    assert first_count == 1
    assert retry_count == 1

    stored_count = await client.count(
        collection_name=collection_name,
        exact=True,
    )

    assert stored_count.count == 1

    points, _ = await client.scroll(
        collection_name=collection_name,
        limit=10,
        with_payload=True,
        with_vectors=True,
    )

    assert len(points) == 1
    assert points[0].id == first_id

    # The retry overwrote the vector associated with the same point ID.
    assert points[0].vector == pytest.approx([0.0, 1.0, 0.0])


# ---------------------------------------------------------------------------
# Real vector retrieval and namespace isolation
# ---------------------------------------------------------------------------


async def test_search_filters_repository_user_and_snapshot(
    qdrant_test_context,
):
    service = qdrant_test_context["service"]
    await service.ensure_collection()

    # Two records belong to the requested namespace.
    # Three more deliberately share two of its identifiers but differ
    # in repository, user, or snapshot.
    test_points = [
        {
            "repository_id": "repo-alpha",
            "user_id": "user-alpha",
            "scan_id": "snapshot-alpha",
            "file_path": "src/high_similarity.py",
            "vector": [1.0, 0.0, 0.0],
        },
        {
            "repository_id": "repo-alpha",
            "user_id": "user-alpha",
            "scan_id": "snapshot-alpha",
            "file_path": "src/low_similarity.py",
            "vector": [0.0, 1.0, 0.0],
        },
        {
            "repository_id": "repo-alpha",
            "user_id": "user-beta",
            "scan_id": "snapshot-alpha",
            "file_path": "other-user/secret.py",
            "vector": [1.0, 0.0, 0.0],
        },
        {
            "repository_id": "repo-alpha",
            "user_id": "user-alpha",
            "scan_id": "snapshot-beta",
            "file_path": "old-snapshot/old.py",
            "vector": [1.0, 0.0, 0.0],
        },
        {
            "repository_id": "repo-beta",
            "user_id": "user-alpha",
            "scan_id": "snapshot-alpha",
            "file_path": "other-repo/secret.py",
            "vector": [1.0, 0.0, 0.0],
        },
    ]

    for index, item in enumerate(test_points):
        await service.upsert_chunks(
            repository_id=item["repository_id"],
            user_id=item["user_id"],
            scan_id=item["scan_id"],
            chunks=[
                make_chunk(
                    file_path=item["file_path"],
                    file_version_id=f"version-{index}",
                    symbol_id=f"symbol-{index}",
                )
            ],
            embeddings=[item["vector"]],
        )

    results = await service.search(
        repository_id="repo-alpha",
        user_id="user-alpha",
        scan_id="snapshot-alpha",
        query_vector=[1.0, 0.0, 0.0],
        limit=10,
    )

    assert len(results) == 2

    returned_paths = {
        item["payload"]["file_path"]
        for item in results
    }

    assert returned_paths == {
        "src/high_similarity.py",
        "src/low_similarity.py",
    }

    # Matching points must be ordered by descending relevance.
    assert results[0]["score"] >= results[1]["score"]
    assert results[0]["payload"]["file_path"] == (
        "src/high_similarity.py"
    )

    # A different user must not see the requested user's results.
    wrong_user_results = await service.search(
        repository_id="repo-alpha",
        user_id="user-beta",
        scan_id="snapshot-alpha",
        query_vector=[1.0, 0.0, 0.0],
        limit=10,
    )

    assert {
        item["payload"]["file_path"] for item in wrong_user_results
    } == {"other-user/secret.py"}

    assert all(
        item["payload"]["repository_id"] == "repo-alpha"
        and item["payload"]["user_id"] == "user-beta"
        and item["payload"]["scan_id"] == "snapshot-alpha"
        for item in wrong_user_results
    )

    # A different snapshot must not see the active snapshot's results.
    wrong_snapshot_results = await service.search(
        repository_id="repo-alpha",
        user_id="user-alpha",
        scan_id="snapshot-beta",
        query_vector=[1.0, 0.0, 0.0],
        limit=10,
    )

    assert {
        item["payload"]["file_path"] for item in wrong_snapshot_results
    } == {"old-snapshot/old.py"}

    assert all(
        item["payload"]["repository_id"] == "repo-alpha"
        and item["payload"]["user_id"] == "user-alpha"
        and item["payload"]["scan_id"] == "snapshot-beta"
        for item in wrong_snapshot_results
    )

    # A different repository must not see these results.
    wrong_repository_results = await service.search(
        repository_id="repo-beta",
        user_id="user-alpha",
        scan_id="snapshot-alpha",
        query_vector=[1.0, 0.0, 0.0],
        limit=10,
    )

    assert {
        item["payload"]["file_path"] for item in wrong_repository_results
    } == {"other-repo/secret.py"}

    assert all(
        item["payload"]["repository_id"] == "repo-beta"
        and item["payload"]["user_id"] == "user-alpha"
        and item["payload"]["scan_id"] == "snapshot-alpha"
        for item in wrong_repository_results
    )
