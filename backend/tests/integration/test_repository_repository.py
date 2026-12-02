import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.models.repository import IndexingStatus, RepositoryModel
from app.repositories.repository_repository import RepositoryRepository


@pytest.mark.integration
async def test_create_repository(test_database, test_user):
    repository = RepositoryRepository(test_database)

    created = await repository.create(
        RepositoryModel(
            user_id=test_user.id,
            github_repo_id=100001,
            full_name="pytest-user/create-test",
            owner="pytest-user",
            name="create-test",
            description="Repository creation test",
            html_url="https://github.com/pytest-user/create-test",
        )
    )

    assert created.id is not None
    assert created.user_id == test_user.id
    assert created.github_repo_id == 100001
    assert created.full_name == "pytest-user/create-test"
    assert created.indexing_status == IndexingStatus.PENDING


@pytest.mark.integration
async def test_get_repository_by_id(
    test_database,
    test_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_id(
        test_repository.id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.id == test_repository.id
    assert fetched.full_name == test_repository.full_name


@pytest.mark.integration
async def test_get_nonexistent_repository(test_database, test_user):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_id(ObjectId(), test_user.id)

    assert fetched is None


@pytest.mark.integration
async def test_repository_ownership_isolation(
    test_database,
    other_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_id(
        other_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_repository_by_github_id(
    test_database,
    test_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_github_repo_id(
        test_repository.github_repo_id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.id == test_repository.id


@pytest.mark.integration
async def test_github_repository_lookup_respects_ownership(
    test_database,
    other_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_github_repo_id(
        other_repository.github_repo_id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_nonexistent_github_repository(
    test_database,
    test_user,
):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_github_repo_id(
        999999999999,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_list_repositories_by_user(
    test_database,
    test_user,
):
    repository = RepositoryRepository(test_database)

    for number in range(3):
        await repository.create(
            RepositoryModel(
                user_id=test_user.id,
                github_repo_id=200001 + number,
                full_name=f"pytest-user/list-test-{number}",
                owner="pytest-user",
                name=f"list-test-{number}",
                html_url=f"https://github.com/pytest-user/list-test-{number}",
            )
        )

    result = await repository.list_by_user(test_user.id)

    assert len(result) == 3
    assert all(item.user_id == test_user.id for item in result)


@pytest.mark.integration
async def test_list_repositories_excludes_other_users(
    test_database,
    test_user,
    other_repository,
):
    repository = RepositoryRepository(test_database)

    result = await repository.list_by_user(test_user.id)

    assert all(
        item.id != other_repository.id
        for item in result
    )


@pytest.mark.integration
async def test_repository_pagination(
    test_database,
    test_user,
):
    repository = RepositoryRepository(test_database)

    for number in range(4):
        await repository.create(
            RepositoryModel(
                user_id=test_user.id,
                github_repo_id=300001 + number,
                full_name=f"pytest-user/page-test-{number}",
                owner="pytest-user",
                name=f"page-test-{number}",
                html_url=f"https://github.com/pytest-user/page-test-{number}",
            )
        )

    first_page = await repository.list_by_user(
        test_user.id,
        skip=0,
        limit=2,
    )

    second_page = await repository.list_by_user(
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
async def test_invalid_repository_pagination(
    test_database,
    test_user,
):
    repository = RepositoryRepository(test_database)

    with pytest.raises(ValueError):
        await repository.list_by_user(test_user.id, skip=-1)

    with pytest.raises(ValueError):
        await repository.list_by_user(test_user.id, limit=0)

    with pytest.raises(ValueError):
        await repository.list_by_user(test_user.id, limit=101)


@pytest.mark.integration
async def test_update_indexing_status(
    test_database,
    test_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    updated = await repository.update_indexing_status(
        test_repository.id,
        test_user.id,
        IndexingStatus.INDEXING,
    )

    assert updated is not None
    assert updated.indexing_status == IndexingStatus.INDEXING


@pytest.mark.integration
async def test_update_indexing_status_with_commit_sha(
    test_database,
    test_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    commit_sha = "a" * 40

    updated = await repository.update_indexing_status(
        test_repository.id,
        test_user.id,
        IndexingStatus.COMPLETED,
        indexed_commit_sha=commit_sha,
    )

    assert updated is not None
    assert updated.indexing_status == IndexingStatus.COMPLETED
    assert updated.indexed_commit_sha == commit_sha


@pytest.mark.integration
async def test_update_status_preserves_existing_commit_sha(
    test_database,
    test_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    commit_sha = "b" * 40

    await repository.update_indexing_status(
        test_repository.id,
        test_user.id,
        IndexingStatus.COMPLETED,
        indexed_commit_sha=commit_sha,
    )

    updated = await repository.update_indexing_status(
        test_repository.id,
        test_user.id,
        IndexingStatus.INDEXING,
    )

    assert updated is not None
    assert updated.indexed_commit_sha == commit_sha


@pytest.mark.integration
async def test_unauthorized_status_update(
    test_database,
    other_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    updated = await repository.update_indexing_status(
        other_repository.id,
        test_user.id,
        IndexingStatus.FAILED,
    )

    assert updated is None

    unchanged = await repository.get_by_id(
        other_repository.id,
        other_repository.user_id,
    )

    assert unchanged is not None
    assert unchanged.indexing_status == IndexingStatus.PENDING


@pytest.mark.integration
async def test_delete_repository(test_database, test_user):
    repository = RepositoryRepository(test_database)

    created = await repository.create(
        RepositoryModel(
            user_id=test_user.id,
            github_repo_id=400001,
            full_name="pytest-user/delete-test",
            owner="pytest-user",
            name="delete-test",
            html_url="https://github.com/pytest-user/delete-test",
        )
    )

    deleted = await repository.delete(created.id, test_user.id)

    assert deleted is True

    fetched = await repository.get_by_id(created.id, test_user.id)
    assert fetched is None


@pytest.mark.integration
async def test_unauthorized_repository_deletion(
    test_database,
    other_repository,
    test_user,
):
    repository = RepositoryRepository(test_database)

    deleted = await repository.delete(
        other_repository.id,
        test_user.id,
    )

    assert deleted is False

    fetched = await repository.get_by_id(
        other_repository.id,
        other_repository.user_id,
    )

    assert fetched is not None


@pytest.mark.integration
async def test_delete_nonexistent_repository(
    test_database,
    test_user,
):
    repository = RepositoryRepository(test_database)

    deleted = await repository.delete(
        ObjectId(),
        test_user.id,
    )

    assert deleted is False


@pytest.mark.integration
async def test_duplicate_github_repository_for_same_user(
    test_database,
    test_user,
):
    repository = RepositoryRepository(test_database)

    model = RepositoryModel(
        user_id=test_user.id,
        github_repo_id=500001,
        full_name="pytest-user/duplicate-test",
        owner="pytest-user",
        name="duplicate-test",
        html_url="https://github.com/pytest-user/duplicate-test",
    )

    await repository.create(model)

    with pytest.raises(DuplicateKeyError):
        await repository.create(model)


@pytest.mark.integration
async def test_same_public_github_repository_allowed_for_different_users(
    test_database,
    test_user,
    other_user,
):
    repository = RepositoryRepository(test_database)

    github_repo_id = 600001

    first = await repository.create(
        RepositoryModel(
            user_id=test_user.id,
            github_repo_id=github_repo_id,
            full_name="pytest-user/shared-repository",
            owner="pytest-user",
            name="shared-repository",
            html_url="https://github.com/pytest-user/shared-repository",
        )
    )

    second = await repository.create(
        RepositoryModel(
            user_id=other_user.id,
            github_repo_id=github_repo_id,
            full_name="pytest-other/shared-repository",
            owner="pytest-other",
            name="shared-repository",
            html_url="https://github.com/pytest-other/shared-repository",
        )
    )

    assert first.id != second.id
    assert first.github_repo_id == second.github_repo_id
    assert first.user_id != second.user_id
