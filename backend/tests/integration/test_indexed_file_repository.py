import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.models.indexed_file import IndexedFileModel, ParsingStatus
from app.repositories.indexed_file_repository import IndexedFileRepository


def make_indexed_file(repository_id, path):
    return IndexedFileModel(
        repository_id=repository_id,
        path=path,
        language="Python",
        blob_sha="a" * 40,
        content_hash="b" * 64,
        size=1024,
    )


@pytest.mark.integration
async def test_create_indexed_file(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(test_repository.id, "app/main.py"),
        test_user.id,
    )

    assert created.id is not None
    assert created.repository_id == test_repository.id
    assert created.path == "app/main.py"
    assert created.language == "Python"
    assert created.size == 1024
    assert created.parsing_status == ParsingStatus.PENDING


@pytest.mark.integration
async def test_create_indexed_file_with_zero_size(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        IndexedFileModel(
            repository_id=test_repository.id,
            path="empty.py",
            blob_sha="c" * 40,
            content_hash="d" * 64,
            size=0,
        ),
        test_user.id,
    )

    assert created.size == 0


@pytest.mark.integration
async def test_create_file_rejects_invalid_negative_size(
    test_repository,
):
    with pytest.raises(ValueError):
        IndexedFileModel(
            repository_id=test_repository.id,
            path="invalid.py",
            blob_sha="a" * 40,
            content_hash="b" * 64,
            size=-1,
        )


@pytest.mark.integration
async def test_get_indexed_file_by_id(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(test_repository.id, "app/service.py"),
        test_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        test_repository.id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.path == "app/service.py"


@pytest.mark.integration
async def test_get_nonexistent_file_by_id(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    fetched = await repository.get_by_id(
        ObjectId(),
        test_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_file_by_path(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    await repository.create(
        make_indexed_file(test_repository.id, "app/main.py"),
        test_user.id,
    )

    fetched = await repository.get_by_path(
        test_repository.id,
        "app/main.py",
        test_user.id,
    )

    assert fetched is not None
    assert fetched.path == "app/main.py"


@pytest.mark.integration
async def test_get_nonexistent_file_by_path(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    fetched = await repository.get_by_path(
        test_repository.id,
        "missing.py",
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_list_files_by_repository(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    paths = ["src/main.py", "src/auth.py", "README.md"]

    for path in paths:
        await repository.create(
            make_indexed_file(test_repository.id, path),
            test_user.id,
        )

    result = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
    )

    assert len(result) == 3
    assert [item.path for item in result] == sorted(paths)


@pytest.mark.integration
async def test_file_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    paths = [
        "a.py",
        "b.py",
        "c.py",
        "d.py",
    ]

    for path in paths:
        await repository.create(
            make_indexed_file(test_repository.id, path),
            test_user.id,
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

    first_ids = {item.id for item in first_page}
    second_ids = {item.id for item in second_page}

    assert first_ids.isdisjoint(second_ids)


@pytest.mark.integration
async def test_invalid_file_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    with pytest.raises(ValueError):
        await repository.list_by_repository(
            test_repository.id,
            test_user.id,
            skip=-1,
        )

    with pytest.raises(ValueError):
        await repository.list_by_repository(
            test_repository.id,
            test_user.id,
            limit=0,
        )

    with pytest.raises(ValueError):
        await repository.list_by_repository(
            test_repository.id,
            test_user.id,
            limit=201,
        )


@pytest.mark.integration
async def test_update_parsing_status(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(test_repository.id, "app/parser.py"),
        test_user.id,
    )

    updated = await repository.update_parsing_status(
        created.id,
        test_repository.id,
        test_user.id,
        ParsingStatus.PARSING,
    )

    assert updated is not None
    assert updated.parsing_status == ParsingStatus.PARSING


@pytest.mark.integration
async def test_update_parsing_status_to_completed(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(test_repository.id, "app/completed.py"),
        test_user.id,
    )

    updated = await repository.update_parsing_status(
        created.id,
        test_repository.id,
        test_user.id,
        ParsingStatus.COMPLETED,
    )

    assert updated is not None
    assert updated.parsing_status == ParsingStatus.COMPLETED


@pytest.mark.integration
async def test_unauthorized_file_creation(
    test_database,
    test_user,
    other_repository,
):
    repository = IndexedFileRepository(test_database)

    with pytest.raises(PermissionError):
        await repository.create(
            make_indexed_file(other_repository.id, "secret.py"),
            test_user.id,
        )


@pytest.mark.integration
async def test_unauthorized_file_retrieval(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(other_repository.id, "private.py"),
        other_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        other_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_unauthorized_path_lookup(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = IndexedFileRepository(test_database)

    await repository.create(
        make_indexed_file(other_repository.id, "private.py"),
        other_user.id,
    )

    fetched = await repository.get_by_path(
        other_repository.id,
        "private.py",
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_unauthorized_repository_listing(
    test_database,
    test_user,
    other_repository,
):
    repository = IndexedFileRepository(test_database)

    result = await repository.list_by_repository(
        other_repository.id,
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_unauthorized_parsing_status_update(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(other_repository.id, "private.py"),
        other_user.id,
    )

    updated = await repository.update_parsing_status(
        created.id,
        other_repository.id,
        test_user.id,
        ParsingStatus.FAILED,
    )

    assert updated is None

    unchanged = await repository.get_by_id(
        created.id,
        other_repository.id,
        other_user.id,
    )

    assert unchanged is not None
    assert unchanged.parsing_status == ParsingStatus.PENDING


@pytest.mark.integration
async def test_delete_indexed_file(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(test_repository.id, "delete-me.py"),
        test_user.id,
    )

    deleted = await repository.delete(
        created.id,
        test_repository.id,
        test_user.id,
    )

    assert deleted is True

    fetched = await repository.get_by_id(
        created.id,
        test_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_unauthorized_file_deletion(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = IndexedFileRepository(test_database)

    created = await repository.create(
        make_indexed_file(other_repository.id, "protected.py"),
        other_user.id,
    )

    deleted = await repository.delete(
        created.id,
        other_repository.id,
        test_user.id,
    )

    assert deleted is False

    fetched = await repository.get_by_id(
        created.id,
        other_repository.id,
        other_user.id,
    )

    assert fetched is not None


@pytest.mark.integration
async def test_delete_nonexistent_file(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    deleted = await repository.delete(
        ObjectId(),
        test_repository.id,
        test_user.id,
    )

    assert deleted is False


@pytest.mark.integration
async def test_duplicate_file_path_rejected(
    test_database,
    test_user,
    test_repository,
):
    repository = IndexedFileRepository(test_database)

    await repository.create(
        make_indexed_file(test_repository.id, "src/duplicate.py"),
        test_user.id,
    )

    with pytest.raises(DuplicateKeyError):
        await repository.create(
            make_indexed_file(test_repository.id, "src/duplicate.py"),
            test_user.id,
        )
