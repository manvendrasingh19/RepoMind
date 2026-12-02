from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId
from pydantic import ValidationError

from app.models.indexing_job import IndexingJobModel, JobStatus
from app.repositories.indexing_job_repository import IndexingJobRepository


def make_job(repository_id, user_id):
    return IndexingJobModel(
        repository_id=repository_id,
        requested_by=user_id,
    )


@pytest.mark.integration
async def test_create_indexing_job(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    assert created.id is not None
    assert created.repository_id == test_repository.id
    assert created.requested_by == test_user.id
    assert created.status == JobStatus.QUEUED
    assert created.progress == 0


@pytest.mark.integration
async def test_create_indexing_job_rejects_unauthorized_user(
    test_database,
    test_user,
    other_repository,
):
    repository = IndexingJobRepository(test_database)

    with pytest.raises(PermissionError):
        await repository.create(
            make_job(other_repository.id, test_user.id)
        )


@pytest.mark.integration
async def test_create_indexing_job_rejects_nonexistent_repository(
    test_database,
    test_user,
):
    repository = IndexingJobRepository(test_database)

    with pytest.raises(PermissionError):
        await repository.create(
            make_job(ObjectId(), test_user.id)
        )


@pytest.mark.integration
async def test_get_indexing_job_by_id(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    fetched = await repository.get_by_id(
        created.id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.id == created.id


@pytest.mark.integration
async def test_get_nonexistent_indexing_job(
    test_database,
    test_user,
):
    repository = IndexingJobRepository(test_database)

    fetched = await repository.get_by_id(
        ObjectId(),
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_indexing_job_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(other_repository.id, other_user.id)
    )

    fetched = await repository.get_by_id(
        created.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_list_indexing_jobs_by_repository(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    for _ in range(3):
        await repository.create(
            make_job(test_repository.id, test_user.id)
        )

    result = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
    )

    assert len(result) == 3
    assert all(
        job.repository_id == test_repository.id
        for job in result
    )


@pytest.mark.integration
async def test_list_indexing_jobs_excludes_other_repositories(
    test_database,
    test_user,
    other_user,
    test_repository,
    other_repository,
):
    repository = IndexingJobRepository(test_database)

    await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.create(
        make_job(other_repository.id, other_user.id)
    )

    result = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
    )

    assert len(result) == 1
    assert result[0].repository_id == test_repository.id


@pytest.mark.integration
async def test_indexing_job_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    for _ in range(5):
        await repository.create(
            make_job(test_repository.id, test_user.id)
        )

    first_page = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
        skip=0,
        limit=2,
    )

    second_page = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
        skip=2,
        limit=2,
    )

    assert len(first_page) == 2
    assert len(second_page) == 2

    assert {job.id for job in first_page}.isdisjoint(
        {job.id for job in second_page}
    )


@pytest.mark.integration
async def test_indexing_job_pagination_rejects_invalid_values(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    with pytest.raises(ValueError, match="skip"):
        await repository.list_by_repository(
            test_repository.id,
            test_user.id,
            skip=-1,
        )

    with pytest.raises(ValueError, match="limit"):
        await repository.list_by_repository(
            test_repository.id,
            test_user.id,
            limit=0,
        )

    with pytest.raises(ValueError, match="limit"):
        await repository.list_by_repository(
            test_repository.id,
            test_user.id,
            limit=101,
        )


@pytest.mark.integration
async def test_list_indexing_jobs_rejects_unauthorized_user(
    test_database,
    test_user,
    other_repository,
):
    repository = IndexingJobRepository(test_database)

    result = await repository.list_by_repository(
        other_repository.id,
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_update_progress_of_running_job(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    running = await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    assert running is not None
    assert running.status == JobStatus.RUNNING

    updated = await repository.update_progress(
        created.id,
        test_user.id,
        45,
    )

    assert updated is not None
    assert updated.progress == 45


@pytest.mark.integration
async def test_update_progress_to_zero_and_one_hundred(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    zero = await repository.update_progress(
        created.id,
        test_user.id,
        0,
    )

    hundred = await repository.update_progress(
        created.id,
        test_user.id,
        100,
    )

    assert zero is not None
    assert zero.progress == 0
    assert hundred is not None
    assert hundred.progress == 100


@pytest.mark.integration
async def test_update_progress_rejects_values_outside_range(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    with pytest.raises(ValueError, match="Progress"):
        await repository.update_progress(
            created.id,
            test_user.id,
            -1,
        )

    with pytest.raises(ValueError, match="Progress"):
        await repository.update_progress(
            created.id,
            test_user.id,
            101,
        )


@pytest.mark.integration
async def test_update_progress_rejects_queued_job(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    with pytest.raises(ValueError, match="running"):
        await repository.update_progress(
            created.id,
            test_user.id,
            50,
        )


@pytest.mark.integration
async def test_update_progress_rejects_nonexistent_job(
    test_database,
    test_user,
):
    repository = IndexingJobRepository(test_database)

    result = await repository.update_progress(
        ObjectId(),
        test_user.id,
        50,
    )

    assert result is None


@pytest.mark.integration
async def test_update_progress_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(other_repository.id, other_user.id)
    )

    await repository.update_status(
        created.id,
        other_user.id,
        JobStatus.RUNNING,
    )

    result = await repository.update_progress(
        created.id,
        test_user.id,
        50,
    )

    assert result is None


@pytest.mark.integration
async def test_transition_queued_job_to_running(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    updated = await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    assert updated is not None
    assert updated.status == JobStatus.RUNNING
    assert updated.started_at is not None
    assert updated.error is None

    stored_repository = await test_database["repositories"].find_one(
        {"_id": test_repository.id}
    )

    assert stored_repository["indexing_status"] == "indexing"


@pytest.mark.integration
async def test_complete_indexing_job(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    updated = await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.COMPLETED,
        indexed_commit_sha="a" * 40,
    )

    assert updated is not None
    assert updated.status == JobStatus.COMPLETED
    assert updated.progress == 100
    assert updated.completed_at is not None
    assert updated.error is None

    stored_repository = await test_database["repositories"].find_one(
        {"_id": test_repository.id}
    )

    assert stored_repository["indexing_status"] == "completed"
    assert stored_repository["indexed_commit_sha"] == "a" * 40


@pytest.mark.integration
async def test_complete_indexing_job_without_commit_sha(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    await test_database["repositories"].update_one(
        {"_id": test_repository.id},
        {"$set": {"indexed_commit_sha": "previous-commit"}},
    )

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    updated = await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.COMPLETED,
    )

    stored_repository = await test_database["repositories"].find_one(
        {"_id": test_repository.id}
    )

    assert updated is not None
    assert stored_repository["indexing_status"] == "completed"
    assert stored_repository["indexed_commit_sha"] == "previous-commit"


@pytest.mark.integration
async def test_fail_indexing_job_with_error(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    updated = await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.FAILED,
        error="Tree-sitter parsing failed.",
    )

    assert updated is not None
    assert updated.status == JobStatus.FAILED
    assert updated.error == "Tree-sitter parsing failed."
    assert updated.completed_at is not None

    stored_repository = await test_database["repositories"].find_one(
        {"_id": test_repository.id}
    )

    assert stored_repository["indexing_status"] == "failed"


@pytest.mark.integration
async def test_fail_indexing_job_uses_default_error(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    updated = await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.FAILED,
    )

    assert updated is not None
    assert updated.error == "Indexing failed."


@pytest.mark.integration
async def test_terminal_job_cannot_be_completed_again(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.COMPLETED,
    )

    with pytest.raises(ValueError, match="Terminal"):
        await repository.update_status(
            created.id,
            test_user.id,
            JobStatus.COMPLETED,
        )


@pytest.mark.integration
async def test_failed_job_cannot_be_restarted(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.FAILED,
        error="Test failure",
    )

    with pytest.raises(ValueError, match="Terminal"):
        await repository.update_status(
            created.id,
            test_user.id,
            JobStatus.RUNNING,
        )


@pytest.mark.integration
async def test_update_status_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(other_repository.id, other_user.id)
    )

    result = await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    assert result is None


@pytest.mark.integration
async def test_update_status_rejects_nonexistent_job(
    test_database,
    test_user,
):
    repository = IndexingJobRepository(test_database)

    result = await repository.update_status(
        ObjectId(),
        test_user.id,
        JobStatus.RUNNING,
    )

    assert result is None


@pytest.mark.integration
async def test_model_rejects_invalid_progress():
    with pytest.raises(ValidationError):
        IndexingJobModel(
            repository_id=ObjectId(),
            requested_by=ObjectId(),
            progress=-1,
        )

    with pytest.raises(ValidationError):
        IndexingJobModel(
            repository_id=ObjectId(),
            requested_by=ObjectId(),
            progress=101,
        )


@pytest.mark.integration
async def test_get_next_queued_job(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    queued = await repository.get_next_queued()

    assert queued is not None
    assert queued.id == created.id
    assert queued.status == JobStatus.QUEUED


@pytest.mark.integration
async def test_get_next_queued_returns_oldest_job(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    older = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    newer = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await test_database["indexing_jobs"].update_one(
        {"_id": older.id},
        {
            "$set": {
                "created_at": datetime.now(UTC) - timedelta(hours=1)
            }
        },
    )

    await test_database["indexing_jobs"].update_one(
        {"_id": newer.id},
        {"$set": {"created_at": datetime.now(UTC)}},
    )

    queued = await repository.get_next_queued()

    assert queued is not None
    assert queued.id == older.id


@pytest.mark.integration
async def test_get_next_queued_ignores_nonqueued_jobs(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexingJobRepository(test_database)

    created = await repository.create(
        make_job(test_repository.id, test_user.id)
    )

    await repository.update_status(
        created.id,
        test_user.id,
        JobStatus.RUNNING,
    )

    queued = await repository.get_next_queued()

    assert queued is None
