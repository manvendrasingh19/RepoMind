from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId

from app.models.conversation import ConversationModel
from app.models.message import MessageModel, MessageRole
from app.repositories.conversation_repository import ConversationRepository


def make_conversation(user_id, repository_id, title="New conversation"):
    return ConversationModel(
        user_id=user_id,
        repository_id=repository_id,
        title=title,
    )


@pytest.mark.integration
async def test_create_conversation(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id, "Architecture discussion")
    )

    assert created.id is not None
    assert created.user_id == test_user.id
    assert created.repository_id == test_repository.id
    assert created.title == "Architecture discussion"


@pytest.mark.integration
async def test_create_conversation_with_default_title(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        ConversationModel(
            user_id=test_user.id,
            repository_id=test_repository.id,
        )
    )

    assert created.title == "New conversation"


@pytest.mark.integration
async def test_create_conversation_rejects_unowned_repository(
    test_database,
    test_user,
    other_repository,
):
    repository = ConversationRepository(test_database)

    conversation = make_conversation(
        test_user.id,
        other_repository.id,
    )

    with pytest.raises(PermissionError):
        await repository.create(conversation)


@pytest.mark.integration
async def test_get_conversation_by_id(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    fetched = await repository.get_by_id(created.id, test_user.id)

    assert fetched is not None
    assert fetched.id == created.id


@pytest.mark.integration
async def test_get_nonexistent_conversation(
    test_database,
    test_user,
):
    repository = ConversationRepository(test_database)

    fetched = await repository.get_by_id(ObjectId(), test_user.id)

    assert fetched is None


@pytest.mark.integration
async def test_get_conversation_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(other_user.id, other_repository.id)
    )

    fetched = await repository.get_by_id(created.id, test_user.id)

    assert fetched is None


@pytest.mark.integration
async def test_list_conversations_by_user(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    for index in range(3):
        await repository.create(
            make_conversation(
                test_user.id,
                test_repository.id,
                f"Conversation {index}",
            )
        )

    result = await repository.list_by_user(test_user.id)

    assert len(result) == 3
    assert all(item.user_id == test_user.id for item in result)


@pytest.mark.integration
async def test_list_conversations_filters_by_repository(
    test_database,
    test_user,
    test_repository,
):
    from app.models.repository import RepositoryModel
    from app.repositories.repository_repository import RepositoryRepository

    repository = ConversationRepository(test_database)

    second_repository = await RepositoryRepository(test_database).create(
        RepositoryModel(
            user_id=test_user.id,
            github_repo_id=ObjectId().__hash__(),
            full_name="pytest-user/second-repository",
            owner="pytest-user",
            name="second-repository",
            html_url="https://github.com/pytest-user/second-repository",
        )
    )

    await repository.create(
        make_conversation(test_user.id, test_repository.id, "First")
    )
    await repository.create(
        make_conversation(test_user.id, second_repository.id, "Second")
    )

    result = await repository.list_by_user(
        test_user.id,
        repository_id=test_repository.id,
    )

    assert len(result) == 1
    assert result[0].repository_id == test_repository.id


@pytest.mark.integration
async def test_list_conversations_excludes_other_users(
    test_database,
    test_user,
    other_user,
    test_repository,
    other_repository,
):
    repository = ConversationRepository(test_database)

    await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )
    await repository.create(
        make_conversation(other_user.id, other_repository.id)
    )

    result = await repository.list_by_user(test_user.id)

    assert len(result) == 1
    assert result[0].user_id == test_user.id


@pytest.mark.integration
async def test_list_conversations_rejects_unowned_repository_filter(
    test_database,
    test_user,
    other_repository,
):
    repository = ConversationRepository(test_database)

    result = await repository.list_by_user(
        test_user.id,
        repository_id=other_repository.id,
    )

    assert result == []


@pytest.mark.integration
async def test_conversation_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    for index in range(5):
        await repository.create(
            make_conversation(
                test_user.id,
                test_repository.id,
                f"Conversation {index}",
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

    assert {item.id for item in first_page}.isdisjoint(
        {item.id for item in second_page}
    )


@pytest.mark.integration
async def test_conversation_pagination_rejects_invalid_values(
    test_database,
    test_user,
):
    repository = ConversationRepository(test_database)

    with pytest.raises(ValueError):
        await repository.list_by_user(test_user.id, skip=-1)

    with pytest.raises(ValueError):
        await repository.list_by_user(test_user.id, limit=0)

    with pytest.raises(ValueError):
        await repository.list_by_user(test_user.id, limit=101)


@pytest.mark.integration
async def test_conversations_are_sorted_by_recent_activity(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    older = await repository.create(
        make_conversation(test_user.id, test_repository.id, "Older")
    )

    newer = await repository.create(
        make_conversation(test_user.id, test_repository.id, "Newer")
    )

    old_time = datetime.now(UTC) - timedelta(days=1)
    new_time = datetime.now(UTC)

    await test_database["conversations"].update_one(
        {"_id": older.id},
        {"$set": {"updated_at": old_time}},
    )

    await test_database["conversations"].update_one(
        {"_id": newer.id},
        {"$set": {"updated_at": new_time}},
    )

    result = await repository.list_by_user(test_user.id)

    assert result[0].id == newer.id
    assert result[1].id == older.id


@pytest.mark.integration
async def test_update_conversation_title(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    updated = await repository.update_title(
        created.id,
        test_user.id,
        "Updated architecture discussion",
    )

    assert updated is not None
    assert updated.title == "Updated architecture discussion"


@pytest.mark.integration
async def test_update_title_strips_whitespace(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    updated = await repository.update_title(
        created.id,
        test_user.id,
        "   Clean title   ",
    )

    assert updated is not None
    assert updated.title == "Clean title"


@pytest.mark.integration
async def test_update_title_rejects_empty_string(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    with pytest.raises(ValueError, match="cannot be empty"):
        await repository.update_title(
            created.id,
            test_user.id,
            "",
        )


@pytest.mark.integration
async def test_update_title_rejects_whitespace_only(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    with pytest.raises(ValueError, match="cannot be empty"):
        await repository.update_title(
            created.id,
            test_user.id,
            "     ",
        )


@pytest.mark.integration
async def test_update_title_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(other_user.id, other_repository.id, "Original")
    )

    updated = await repository.update_title(
        created.id,
        test_user.id,
        "Unauthorized change",
    )

    assert updated is None

    unchanged = await repository.get_by_id(created.id, other_user.id)

    assert unchanged is not None
    assert unchanged.title == "Original"


@pytest.mark.integration
async def test_update_title_changes_activity_timestamp(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    updated = await repository.update_title(
        created.id,
        test_user.id,
        "New title",
    )

    assert updated is not None
    assert updated.updated_at >= created.updated_at


@pytest.mark.integration
async def test_touch_updates_activity_timestamp(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    updated = await repository.touch(created.id, test_user.id)

    assert updated is not None
    assert updated.updated_at >= created.updated_at


@pytest.mark.integration
async def test_touch_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(other_user.id, other_repository.id)
    )

    updated = await repository.touch(created.id, test_user.id)

    assert updated is None


@pytest.mark.integration
async def test_delete_conversation(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    deleted = await repository.delete(created.id, test_user.id)

    assert deleted is True
    assert await repository.get_by_id(created.id, test_user.id) is None


@pytest.mark.integration
async def test_delete_nonexistent_conversation(
    test_database,
    test_user,
):
    repository = ConversationRepository(test_database)

    deleted = await repository.delete(ObjectId(), test_user.id)

    assert deleted is False


@pytest.mark.integration
async def test_delete_conversation_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(other_user.id, other_repository.id)
    )

    deleted = await repository.delete(created.id, test_user.id)

    assert deleted is False
    assert await repository.get_by_id(created.id, other_user.id) is not None


@pytest.mark.integration
async def test_delete_conversation_cascades_messages(
    test_database,
    test_user,
    test_repository,
):
    repository = ConversationRepository(test_database)

    created = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    messages = test_database["messages"]

    await messages.insert_many(
        [
            MessageModel(
                conversation_id=created.id,
                role=MessageRole.USER,
                content="How does authentication work?",
            ).model_dump(by_alias=True, mode="python"),
            MessageModel(
                conversation_id=created.id,
                role=MessageRole.ASSISTANT,
                content="Authentication is handled by...",
            ).model_dump(by_alias=True, mode="python"),
        ]
    )

    assert await messages.count_documents(
        {"conversation_id": created.id}
    ) == 2

    deleted = await repository.delete(created.id, test_user.id)

    assert deleted is True

    assert await messages.count_documents(
        {"conversation_id": created.id}
    ) == 0


@pytest.mark.integration
async def test_delete_conversation_does_not_delete_other_users_messages(
    test_database,
    test_user,
    other_user,
    test_repository,
    other_repository,
):
    repository = ConversationRepository(test_database)

    owned = await repository.create(
        make_conversation(test_user.id, test_repository.id)
    )

    other = await repository.create(
        make_conversation(other_user.id, other_repository.id)
    )

    messages = test_database["messages"]

    await messages.insert_one(
        MessageModel(
            conversation_id=other.id,
            role=MessageRole.USER,
            content="Keep this message",
        ).model_dump(by_alias=True, mode="python")
    )

    deleted = await repository.delete(owned.id, test_user.id)

    assert deleted is True

    assert await messages.count_documents(
        {"conversation_id": other.id}
    ) == 1
