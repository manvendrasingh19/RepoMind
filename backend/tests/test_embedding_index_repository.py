from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.models.embedding_index import (
    EmbeddingIndexModel,
    EmbeddingIndexStatus,
)
from app.models.indexing_snapshot import SnapshotStatus
from app.repositories.embedding_index_repository import (
    EmbeddingIndexRepository,
)

pytestmark = pytest.mark.unit


class FakeCollection:
    def __init__(self, find_one_result=None, matched_count=1):
        self.find_one_result = find_one_result
        self.matched_count = matched_count
        self.find_one_calls = []
        self.update_one_calls = []

    async def find_one(self, query, projection=None):
        self.find_one_calls.append({
            "query": query,
            "projection": projection,
        })
        return self.find_one_result

    async def update_one(self, query, update, upsert=False):
        self.update_one_calls.append({
            "query": query,
            "update": update,
            "upsert": upsert,
        })
        return SimpleNamespace(matched_count=self.matched_count)


class FakeDatabase:
    def __init__(
        self,
        snapshots=None,
        repositories=None,
        embedding_indexes=None,
    ):
        self.collections = {
            "indexing_snapshots": snapshots or FakeCollection(),
            "repositories": repositories or FakeCollection(),
            "embedding_indexes": embedding_indexes or FakeCollection(),
        }

    def __getitem__(self, collection_name):
        return self.collections[collection_name]


@pytest.fixture
def identifiers():
    return {
        "repository_id": ObjectId(),
        "scan_id": ObjectId(),
        "user_id": ObjectId(),
    }


def make_repository(
    identifiers,
    *,
    snapshot=None,
    owned_repository=None,
    embedding_document=None,
    matched_count=1,
):
    database = FakeDatabase(
        snapshots=FakeCollection(snapshot),
        repositories=FakeCollection(owned_repository),
        embedding_indexes=FakeCollection(
            embedding_document,
            matched_count=matched_count,
        ),
    )
    return EmbeddingIndexRepository(database), database


def make_record(identifiers):
    return EmbeddingIndexModel(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        embedding_model="test-embedding-model",
        embedding_dimension=3,
    )


def owned_snapshot():
    return {"_id": ObjectId()}


def owned_repository():
    return {"_id": ObjectId()}


async def test_verify_snapshot_access_accepts_owned_snapshot(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
    )

    allowed = await repository._verify_snapshot_access(
        identifiers["repository_id"],
        identifiers["scan_id"],
        identifiers["user_id"],
    )

    assert allowed is True

    snapshot_query = (
        database["indexing_snapshots"].find_one_calls[0]["query"]
    )
    assert snapshot_query == {
        "_id": identifiers["scan_id"],
        "repository_id": identifiers["repository_id"],
        "requested_by": identifiers["user_id"],
    }

    repository_query = (
        database["repositories"].find_one_calls[0]["query"]
    )
    assert repository_query == {
        "_id": identifiers["repository_id"],
        "user_id": identifiers["user_id"],
    }


async def test_verify_snapshot_access_requires_building_status(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
    )

    allowed = await repository._verify_snapshot_access(
        identifiers["repository_id"],
        identifiers["scan_id"],
        identifiers["user_id"],
        require_building=True,
    )

    assert allowed is True
    assert (
        database["indexing_snapshots"].find_one_calls[0]["query"]["status"]
        == SnapshotStatus.BUILDING.value
    )


async def test_verify_snapshot_access_allows_building_or_ready(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
    )

    allowed = await repository._verify_snapshot_access(
        identifiers["repository_id"],
        identifiers["scan_id"],
        identifiers["user_id"],
        allow_ready=True,
    )

    assert allowed is True

    status_filter = (
        database["indexing_snapshots"].find_one_calls[0]["query"]["status"]
    )
    assert status_filter == {
        "$in": [
            SnapshotStatus.BUILDING.value,
            SnapshotStatus.READY.value,
        ]
    }


async def test_verify_snapshot_access_rejects_unowned_snapshot(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=None,
        owned_repository=owned_repository(),
    )

    allowed = await repository._verify_snapshot_access(
        identifiers["repository_id"],
        identifiers["scan_id"],
        identifiers["user_id"],
    )

    assert allowed is False
    assert database["repositories"].find_one_calls == []


async def test_verify_snapshot_access_rejects_unowned_repository(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=None,
    )

    allowed = await repository._verify_snapshot_access(
        identifiers["repository_id"],
        identifiers["scan_id"],
        identifiers["user_id"],
    )

    assert allowed is False
    assert len(database["repositories"].find_one_calls) == 1


async def test_start_indexing_creates_running_record_for_owned_snapshot(
    identifiers,
):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
    )
    record = make_record(identifiers)

    await repository.start_indexing(
        record=record,
        user_id=identifiers["user_id"],
    )

    calls = database["embedding_indexes"].update_one_calls
    assert len(calls) == 1

    call = calls[0]
    assert call["query"] == {
        "repository_id": identifiers["repository_id"],
        "scan_id": identifiers["scan_id"],
    }
    assert call["upsert"] is True

    update = call["update"]
    assert update["$set"]["status"] == EmbeddingIndexStatus.RUNNING.value
    assert update["$set"]["embedding_model"] == "test-embedding-model"
    assert update["$set"]["embedding_dimension"] == 3
    assert update["$set"]["total_chunks"] == 0
    assert update["$set"]["indexed_chunks"] == 0
    assert update["$set"]["error"] is None
    assert update["$set"]["started_at"] is not None
    assert update["$set"]["completed_at"] is None

    assert update["$setOnInsert"]["_id"] == record.id
    assert update["$setOnInsert"]["created_at"] == record.created_at


async def test_start_indexing_rejects_unowned_snapshot(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=None,
    )

    with pytest.raises(PermissionError, match="access denied"):
        await repository.start_indexing(
            record=make_record(identifiers),
            user_id=identifiers["user_id"],
        )

    assert database["embedding_indexes"].update_one_calls == []


@pytest.mark.parametrize(
    ("total_chunks", "indexed_chunks"),
    [
        (-1, 0),
        (5, -1),
        (5, 6),
    ],
)
async def test_update_progress_rejects_invalid_counts(
    identifiers,
    total_chunks,
    indexed_chunks,
):
    repository, database = make_repository(identifiers)

    with pytest.raises(ValueError, match="Invalid embedding progress"):
        await repository.update_progress(
            repository_id=identifiers["repository_id"],
            scan_id=identifiers["scan_id"],
            user_id=identifiers["user_id"],
            total_chunks=total_chunks,
            indexed_chunks=indexed_chunks,
        )

    assert database["embedding_indexes"].update_one_calls == []


async def test_update_progress_updates_only_running_record(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
    )

    updated = await repository.update_progress(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
        total_chunks=20,
        indexed_chunks=8,
    )

    assert updated is True

    call = database["embedding_indexes"].update_one_calls[0]
    assert call["query"] == {
        "repository_id": identifiers["repository_id"],
        "scan_id": identifiers["scan_id"],
        "status": EmbeddingIndexStatus.RUNNING.value,
    }
    assert call["update"]["$set"]["total_chunks"] == 20
    assert call["update"]["$set"]["indexed_chunks"] == 8
    assert call["update"]["$set"]["updated_at"] is not None


async def test_update_progress_returns_false_when_no_running_record_matches(
    identifiers,
):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
        matched_count=0,
    )

    updated = await repository.update_progress(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
        total_chunks=10,
        indexed_chunks=4,
    )

    assert updated is False
    assert len(database["embedding_indexes"].update_one_calls) == 1


@pytest.mark.parametrize(
    ("total_chunks", "indexed_chunks"),
    [
        (5, 4),
        (-1, -1),
    ],
)
async def test_mark_completed_rejects_incomplete_counts(
    identifiers,
    total_chunks,
    indexed_chunks,
):
    repository, database = make_repository(identifiers)

    with pytest.raises(ValueError, match="indexing is incomplete"):
        await repository.mark_completed(
            repository_id=identifiers["repository_id"],
            scan_id=identifiers["scan_id"],
            user_id=identifiers["user_id"],
            total_chunks=total_chunks,
            indexed_chunks=indexed_chunks,
        )

    assert database["embedding_indexes"].update_one_calls == []


async def test_mark_completed_requires_complete_running_record(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
    )

    completed = await repository.mark_completed(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
        total_chunks=10,
        indexed_chunks=10,
    )

    assert completed is True

    call = database["embedding_indexes"].update_one_calls[0]
    assert call["query"]["status"] == EmbeddingIndexStatus.RUNNING.value

    update = call["update"]["$set"]
    assert update["status"] == EmbeddingIndexStatus.COMPLETED.value
    assert update["total_chunks"] == 10
    assert update["indexed_chunks"] == 10
    assert update["error"] is None
    assert update["completed_at"] is not None


async def test_mark_failed_records_truncated_error(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
    )
    long_error = "failure " * 300

    failed = await repository.mark_failed(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
        error=long_error,
    )

    assert failed is True

    call = database["embedding_indexes"].update_one_calls[0]
    assert call["query"]["status"] == {
        "$ne": EmbeddingIndexStatus.COMPLETED.value
    }

    update = call["update"]["$set"]
    assert update["status"] == EmbeddingIndexStatus.FAILED.value
    assert update["error"] == long_error[:1000]
    assert len(update["error"]) == 1000


async def test_mark_failed_does_not_overwrite_completed_record(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
        matched_count=0,
    )

    failed = await repository.mark_failed(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
        error="late failure",
    )

    assert failed is False

    query = database["embedding_indexes"].update_one_calls[0]["query"]
    assert query["status"] == {
        "$ne": EmbeddingIndexStatus.COMPLETED.value
    }


async def test_mark_failed_rejects_unowned_snapshot(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=None,
    )

    with pytest.raises(PermissionError, match="access denied"):
        await repository.mark_failed(
            repository_id=identifiers["repository_id"],
            scan_id=identifiers["scan_id"],
            user_id=identifiers["user_id"],
            error="failure",
        )

    assert database["embedding_indexes"].update_one_calls == []


async def test_get_by_snapshot_returns_validated_owned_record(identifiers):
    document = EmbeddingIndexModel(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        embedding_model="test-model",
        embedding_dimension=3,
        status=EmbeddingIndexStatus.COMPLETED,
        total_chunks=10,
        indexed_chunks=10,
    ).model_dump(by_alias=True)

    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
        embedding_document=document,
    )

    result = await repository.get_by_snapshot(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
    )

    assert result is not None
    assert isinstance(result, EmbeddingIndexModel)
    assert result.status == EmbeddingIndexStatus.COMPLETED
    assert result.total_chunks == 10
    assert result.indexed_chunks == 10

    query = database["embedding_indexes"].find_one_calls[0]["query"]
    assert query == {
        "repository_id": identifiers["repository_id"],
        "scan_id": identifiers["scan_id"],
    }


async def test_get_by_snapshot_returns_none_for_unowned_snapshot(identifiers):
    repository, database = make_repository(
        identifiers,
        snapshot=None,
        embedding_document={},
    )

    result = await repository.get_by_snapshot(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
    )

    assert result is None
    assert database["embedding_indexes"].find_one_calls == []


async def test_get_by_snapshot_returns_none_when_record_is_missing(
    identifiers,
):
    repository, database = make_repository(
        identifiers,
        snapshot=owned_snapshot(),
        owned_repository=owned_repository(),
        embedding_document=None,
    )

    result = await repository.get_by_snapshot(
        repository_id=identifiers["repository_id"],
        scan_id=identifiers["scan_id"],
        user_id=identifiers["user_id"],
    )

    assert result is None
    assert len(database["embedding_indexes"].find_one_calls) == 1
