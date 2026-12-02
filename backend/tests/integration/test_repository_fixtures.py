import pytest

from app.repositories.repository_repository import RepositoryRepository


@pytest.mark.integration
async def test_user_fixture(test_user):
    assert test_user.id is not None
    assert test_user.username.startswith("pytest-user-")


@pytest.mark.integration
async def test_other_user_fixture(other_user):
    assert other_user.id is not None
    assert other_user.username.startswith("pytest-other-user-")


@pytest.mark.integration
async def test_repository_fixture(test_database, test_user, test_repository):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_id(
        test_repository.id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.user_id == test_user.id


@pytest.mark.integration
async def test_repository_ownership_isolation(
    test_database,
    test_user,
    other_repository,
):
    repository = RepositoryRepository(test_database)

    fetched = await repository.get_by_id(
        other_repository.id,
        test_user.id,
    )

    assert fetched is None
