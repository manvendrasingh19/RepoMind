
import pytest
from bson import ObjectId

from app.models.user import UserModel
from app.repositories.user_repository import UserRepository


@pytest.mark.integration
async def test_create_user(test_database):
    repository = UserRepository(test_database)

    user = UserModel(
        github_id=987654321,
        username="test-create-user",
        email="create@example.com",
        avatar_url="https://example.com/avatar.png",
    )

    created = await repository.create(user)

    assert created.id == user.id
    assert created.github_id == 987654321
    assert created.username == "test-create-user"
    assert created.email == "create@example.com"
    assert created.avatar_url == "https://example.com/avatar.png"


@pytest.mark.integration
async def test_get_user_by_id(test_database, test_user):
    repository = UserRepository(test_database)

    fetched = await repository.get_by_id(test_user.id)

    assert fetched is not None
    assert fetched.id == test_user.id
    assert fetched.username == test_user.username


@pytest.mark.integration
async def test_get_nonexistent_user_by_id(test_database):
    repository = UserRepository(test_database)

    fetched = await repository.get_by_id(ObjectId())

    assert fetched is None


@pytest.mark.integration
async def test_get_user_by_github_id(test_database, test_user):
    repository = UserRepository(test_database)

    fetched = await repository.get_by_github_id(
        test_user.github_id
    )

    assert fetched is not None
    assert fetched.id == test_user.id
    assert fetched.github_id == test_user.github_id


@pytest.mark.integration
async def test_get_nonexistent_user_by_github_id(test_database):
    repository = UserRepository(test_database)

    fetched = await repository.get_by_github_id(999999999999)

    assert fetched is None


@pytest.mark.integration
async def test_update_user_profile(test_database, test_user):
    repository = UserRepository(test_database)

    updated = await repository.update(
        test_user.id,
        {
            "username": "updated-pytest-user",
            "email": "updated@example.com",
            "avatar_url": "https://example.com/updated.png",
        },
    )

    assert updated is not None
    assert updated.username == "updated-pytest-user"
    assert updated.email == "updated@example.com"
    assert updated.avatar_url == "https://example.com/updated.png"
    assert updated.updated_at >= test_user.updated_at


@pytest.mark.integration
async def test_update_user_with_single_field(test_database, test_user):
    repository = UserRepository(test_database)

    updated = await repository.update(
        test_user.id,
        {"username": "single-field-update"},
    )

    assert updated is not None
    assert updated.username == "single-field-update"
    assert updated.github_id == test_user.github_id


@pytest.mark.integration
async def test_update_rejects_empty_updates(test_database, test_user):
    repository = UserRepository(test_database)

    with pytest.raises(ValueError):
        await repository.update(test_user.id, {})


@pytest.mark.integration
async def test_update_rejects_unsupported_fields(test_database, test_user):
    repository = UserRepository(test_database)

    with pytest.raises(ValueError):
        await repository.update(
            test_user.id,
            {
                "github_id": 123456,
            },
        )


@pytest.mark.integration
async def test_update_rejects_mixed_supported_and_unsupported_fields(
    test_database,
    test_user,
):
    repository = UserRepository(test_database)

    with pytest.raises(ValueError):
        await repository.update(
            test_user.id,
            {
                "username": "should-not-update",
                "github_id": 123456,
            },
        )

    unchanged = await repository.get_by_id(test_user.id)

    assert unchanged is not None
    assert unchanged.username == test_user.username


@pytest.mark.integration
async def test_update_nonexistent_user(test_database):
    repository = UserRepository(test_database)

    updated = await repository.update(
        ObjectId(),
        {"username": "missing-user"},
    )

    assert updated is None


@pytest.mark.integration
async def test_delete_user(test_database):
    repository = UserRepository(test_database)

    user = await repository.create(
        UserModel(
            github_id=987654322,
            username="test-delete-user",
        )
    )

    deleted = await repository.delete(user.id)

    assert deleted is True
    assert await repository.get_by_id(user.id) is None


@pytest.mark.integration
async def test_delete_nonexistent_user(test_database):
    repository = UserRepository(test_database)

    deleted = await repository.delete(ObjectId())

    assert deleted is False
