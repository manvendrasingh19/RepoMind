from datetime import UTC, datetime

import pytest
from pymongo.errors import DuplicateKeyError

from app.models.embedding_index import (
    EmbeddingIndexModel,
    EmbeddingIndexStatus,
)
from app.models.indexing_snapshot import (
    IndexingSnapshotModel,
    SnapshotStatus,
)
from app.repositories.embedding_index_repository import (
    EmbeddingIndexRepository,
)


async def create_snapshot(
    database,
    repository_id,
    user_id,
    status=SnapshotStatus.BUILDING,
):
    snapshot = IndexingSnapshotModel(
        repository_id=repository_id,
        requested_by=user_id,
        commit_sha="integration-test-commit",
        status=status,
    )

    await database["indexing_snapshots"].insert_one(
        snapshot.model_dump(by_alias=True, mode="python")
    )

    return snapshot


def make_embedding_record(snapshot):
    return EmbeddingIndexModel(
        repository_id=snapshot.repository_id,
        scan_id=snapshot.id,
        embedding_model="test-embedding-model",
        embedding_dimension=3,
    )


async def get_embedding_document(database, snapshot):
    return await database["embedding_indexes"].find_one(
        {
            "repository_id": snapshot.repository_id,
            "scan_id": snapshot.id,
        }
    )


# ---------------------------------------------------------------------------
# Starting and resetting semantic indexing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "snapshot_status",
    [
        SnapshotStatus.BUILDING,
        SnapshotStatus.READY,
    ],
)
async def test_start_indexing_persists_running_record(
    test_database,
    test_repository,
    test_user,
    snapshot_status,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
        snapshot_status,
    )

    repository = EmbeddingIndexRepository(test_database)
    record = make_embedding_record(snapshot)

    await repository.start_indexing(
        record=record,
        user_id=test_user.id,
    )

    document = await get_embedding_document(test_database, snapshot)

    assert document is not None

    stored = EmbeddingIndexModel.model_validate(document)

    assert stored.id == record.id
    assert stored.repository_id == test_repository.id
    assert stored.scan_id == snapshot.id
    assert stored.status == EmbeddingIndexStatus.RUNNING
    assert stored.embedding_model == "test-embedding-model"
    assert stored.embedding_dimension == 3
    assert stored.total_chunks == 0
    assert stored.indexed_chunks == 0
    assert stored.error is None
    assert stored.started_at is not None
    assert stored.completed_at is None


async def test_start_indexing_resets_existing_record_without_duplicate(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
        SnapshotStatus.READY,
    )

    old_record = EmbeddingIndexModel(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        embedding_model="old-model",
        embedding_dimension=3,
        status=EmbeddingIndexStatus.COMPLETED,
        total_chunks=12,
        indexed_chunks=12,
        error="old error",
        completed_at=datetime.now(UTC),
    )

    await test_database["embedding_indexes"].insert_one(
        old_record.model_dump(by_alias=True, mode="python")
    )

    repository = EmbeddingIndexRepository(test_database)

    new_record = make_embedding_record(snapshot)

    await repository.start_indexing(
        record=new_record,
        user_id=test_user.id,
    )

    document = await get_embedding_document(test_database, snapshot)

    assert document is not None
    assert document["_id"] == old_record.id
    assert document["status"] == EmbeddingIndexStatus.RUNNING.value
    assert document["embedding_model"] == "test-embedding-model"
    assert document["total_chunks"] == 0
    assert document["indexed_chunks"] == 0
    assert document["error"] is None
    assert document["completed_at"] is None

    assert await test_database["embedding_indexes"].count_documents(
        {
            "repository_id": test_repository.id,
            "scan_id": snapshot.id,
        }
    ) == 1


async def test_start_indexing_rejects_snapshot_owned_by_another_user(
    test_database,
    test_repository,
    test_user,
    other_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        other_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    with pytest.raises(PermissionError):
        await repository.start_indexing(
            record=make_embedding_record(snapshot),
            user_id=test_user.id,
        )

    assert await get_embedding_document(test_database, snapshot) is None


async def test_start_indexing_rejects_repository_owned_by_another_user(
    test_database,
    test_user,
    other_repository,
):
    # The snapshot references the other user's repository, but claims
    # that the requesting user created it. Repository ownership must
    # independently reject this combination.
    snapshot = await create_snapshot(
        test_database,
        other_repository.id,
        test_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    with pytest.raises(PermissionError):
        await repository.start_indexing(
            record=make_embedding_record(snapshot),
            user_id=test_user.id,
        )

    assert await get_embedding_document(test_database, snapshot) is None


# ---------------------------------------------------------------------------
# Progress and completion
# ---------------------------------------------------------------------------


async def test_update_progress_persists_running_counts(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
        SnapshotStatus.READY,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    updated = await repository.update_progress(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=20,
        indexed_chunks=8,
    )

    assert updated is True

    document = await get_embedding_document(test_database, snapshot)

    assert document["status"] == EmbeddingIndexStatus.RUNNING.value
    assert document["total_chunks"] == 20
    assert document["indexed_chunks"] == 8


async def test_update_progress_returns_false_after_completion(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    await repository.mark_completed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=5,
        indexed_chunks=5,
    )

    updated = await repository.update_progress(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=10,
        indexed_chunks=6,
    )

    assert updated is False

    document = await get_embedding_document(test_database, snapshot)

    assert document["status"] == EmbeddingIndexStatus.COMPLETED.value
    assert document["total_chunks"] == 5
    assert document["indexed_chunks"] == 5


async def test_mark_completed_persists_completion_and_preserves_snapshot(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
        SnapshotStatus.READY,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    completed = await repository.mark_completed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=10,
        indexed_chunks=10,
    )

    assert completed is True

    embedding_document = await get_embedding_document(
        test_database,
        snapshot,
    )

    assert embedding_document["status"] == (
        EmbeddingIndexStatus.COMPLETED.value
    )
    assert embedding_document["total_chunks"] == 10
    assert embedding_document["indexed_chunks"] == 10
    assert embedding_document["error"] is None
    assert embedding_document["completed_at"] is not None

    snapshot_document = await test_database["indexing_snapshots"].find_one(
        {"_id": snapshot.id}
    )

    assert snapshot_document["status"] == SnapshotStatus.READY.value


async def test_mark_completed_accepts_empty_semantic_index(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    completed = await repository.mark_completed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=0,
        indexed_chunks=0,
    )

    assert completed is True

    document = await get_embedding_document(test_database, snapshot)

    assert document["status"] == EmbeddingIndexStatus.COMPLETED.value
    assert document["total_chunks"] == 0
    assert document["indexed_chunks"] == 0


async def test_mark_completed_returns_false_without_running_record(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    completed = await repository.mark_completed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=5,
        indexed_chunks=5,
    )

    assert completed is False
    assert await get_embedding_document(test_database, snapshot) is None


# ---------------------------------------------------------------------------
# Failure isolation from AST snapshot status
# ---------------------------------------------------------------------------


async def test_mark_failed_persists_error_without_changing_snapshot(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
        SnapshotStatus.READY,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    long_error = "embedding failure " * 100

    failed = await repository.mark_failed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        error=long_error,
    )

    assert failed is True

    embedding_document = await get_embedding_document(
        test_database,
        snapshot,
    )

    assert embedding_document["status"] == EmbeddingIndexStatus.FAILED.value
    assert embedding_document["error"] == long_error[:1000]
    assert len(embedding_document["error"]) == 1000

    snapshot_document = await test_database["indexing_snapshots"].find_one(
        {"_id": snapshot.id}
    )

    assert snapshot_document["status"] == SnapshotStatus.READY.value


async def test_mark_failed_does_not_overwrite_completed_record(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    await repository.mark_completed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=7,
        indexed_chunks=7,
    )

    failed = await repository.mark_failed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        error="late failure",
    )

    assert failed is False

    document = await get_embedding_document(test_database, snapshot)

    assert document["status"] == EmbeddingIndexStatus.COMPLETED.value
    assert document["error"] is None
    assert document["total_chunks"] == 7
    assert document["indexed_chunks"] == 7


# ---------------------------------------------------------------------------
# Retrieval and ownership
# ---------------------------------------------------------------------------


async def test_get_by_snapshot_returns_persisted_owned_record(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    await repository.mark_completed(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
        total_chunks=4,
        indexed_chunks=4,
    )

    result = await repository.get_by_snapshot(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=test_user.id,
    )

    assert result is not None
    assert isinstance(result, EmbeddingIndexModel)
    assert result.repository_id == test_repository.id
    assert result.scan_id == snapshot.id
    assert result.status == EmbeddingIndexStatus.COMPLETED
    assert result.total_chunks == 4
    assert result.indexed_chunks == 4


async def test_get_by_snapshot_rejects_another_user(
    test_database,
    test_repository,
    test_user,
    other_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
    )

    repository = EmbeddingIndexRepository(test_database)

    await repository.start_indexing(
        record=make_embedding_record(snapshot),
        user_id=test_user.id,
    )

    result = await repository.get_by_snapshot(
        repository_id=test_repository.id,
        scan_id=snapshot.id,
        user_id=other_user.id,
    )

    assert result is None


# ---------------------------------------------------------------------------
# Database uniqueness constraint
# ---------------------------------------------------------------------------


async def test_embedding_index_unique_repository_snapshot_constraint(
    test_database,
    test_repository,
    test_user,
):
    snapshot = await create_snapshot(
        test_database,
        test_repository.id,
        test_user.id,
    )

    first_record = make_embedding_record(snapshot)
    second_record = make_embedding_record(snapshot)

    await test_database["embedding_indexes"].insert_one(
        first_record.model_dump(by_alias=True, mode="python")
    )

    with pytest.raises(DuplicateKeyError):
        await test_database["embedding_indexes"].insert_one(
            second_record.model_dump(by_alias=True, mode="python")
        )

    assert await test_database["embedding_indexes"].count_documents(
        {
            "repository_id": test_repository.id,
            "scan_id": snapshot.id,
        }
    ) == 1
