from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId
from pydantic import ValidationError

from app.models.conversation import ConversationModel
from app.models.message import (
    MessageCitation,
    MessageModel,
    MessageRole,
)
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository


async def create_conversation(database, user_id, repository_id):
    repository = ConversationRepository(database)

    return await repository.create(
        ConversationModel(
            user_id=user_id,
            repository_id=repository_id,
            title="Message repository test",
        )
    )


def make_message(conversation_id, role, content, citations=None):
    return MessageModel(
        conversation_id=conversation_id,
        role=role,
        content=content,
        citations=citations or [],
    )


@pytest.mark.integration
async def test_create_user_message(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "How does authentication work?",
        ),
        test_user.id,
    )

    assert created.id is not None
    assert created.conversation_id == conversation.id
    assert created.role == MessageRole.USER
    assert created.content == "How does authentication work?"


@pytest.mark.integration
async def test_create_assistant_message(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.ASSISTANT,
            "Authentication is implemented in the auth service.",
        ),
        test_user.id,
    )

    assert created.role == MessageRole.ASSISTANT


@pytest.mark.integration
async def test_create_system_message(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.SYSTEM,
            "You are RepoMind, a codebase intelligence assistant.",
        ),
        test_user.id,
    )

    assert created.role == MessageRole.SYSTEM


@pytest.mark.integration
async def test_create_message_with_code_citations(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    file_id = ObjectId()
    symbol_id = ObjectId()

    citation = MessageCitation(
        file_id=file_id,
        file_path="backend/app/services/auth.py",
        start_line=15,
        end_line=35,
        symbol_id=symbol_id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.ASSISTANT,
            "The authentication logic is implemented here.",
            citations=[citation],
        ),
        test_user.id,
    )

    assert len(created.citations) == 1
    assert created.citations[0].file_id == file_id
    assert created.citations[0].file_path == "backend/app/services/auth.py"
    assert created.citations[0].start_line == 15
    assert created.citations[0].end_line == 35
    assert created.citations[0].symbol_id == symbol_id


@pytest.mark.integration
async def test_create_citation_without_symbol_id(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    citation = MessageCitation(
        file_id=ObjectId(),
        file_path="backend/app/main.py",
        start_line=1,
        end_line=20,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.ASSISTANT,
            "See the application entry point.",
            citations=[citation],
        ),
        test_user.id,
    )

    assert created.citations[0].symbol_id is None


@pytest.mark.integration
async def test_create_message_with_no_citations(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Explain the project structure.",
        ),
        test_user.id,
    )

    assert created.citations == []


@pytest.mark.integration
async def test_create_message_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        other_user.id,
        other_repository.id,
    )

    with pytest.raises(PermissionError):
        await repository.create(
            make_message(
                conversation.id,
                MessageRole.USER,
                "Unauthorized message",
            ),
            test_user.id,
        )


@pytest.mark.integration
async def test_create_message_rejects_nonexistent_conversation(
    test_database,
    test_user,
):
    repository = MessageRepository(test_database)

    with pytest.raises(PermissionError):
        await repository.create(
            make_message(
                ObjectId(),
                MessageRole.USER,
                "Message without conversation",
            ),
            test_user.id,
        )


@pytest.mark.integration
async def test_get_message_by_id(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Find this message.",
        ),
        test_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        conversation.id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.content == "Find this message."


@pytest.mark.integration
async def test_get_nonexistent_message(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    fetched = await repository.get_by_id(
        ObjectId(),
        conversation.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_message_rejects_wrong_conversation(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    first = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    second = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            first.id,
            MessageRole.USER,
            "This belongs to the first conversation.",
        ),
        test_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        second.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_message_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        other_user.id,
        other_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Private message",
        ),
        other_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        conversation.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_list_messages_by_conversation(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    roles = [
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.USER,
    ]

    for index, role in enumerate(roles):
        await repository.create(
            make_message(
                conversation.id,
                role,
                f"Message {index}",
            ),
            test_user.id,
        )

    result = await repository.list_by_conversation(
        conversation.id,
        test_user.id,
    )

    assert len(result) == 3
    assert [message.content for message in result] == [
        "Message 0",
        "Message 1",
        "Message 2",
    ]


@pytest.mark.integration
async def test_messages_are_sorted_chronologically(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    first = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "First message",
        ),
        test_user.id,
    )

    second = await repository.create(
        make_message(
            conversation.id,
            MessageRole.ASSISTANT,
            "Second message",
        ),
        test_user.id,
    )

    third = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Third message",
        ),
        test_user.id,
    )

    base_time = datetime.now(UTC)

    for message, offset in [
        (first, 1),
        (second, 2),
        (third, 3),
    ]:
        await test_database["messages"].update_one(
            {"_id": message.id},
            {
                "$set": {
                    "created_at": base_time + timedelta(seconds=offset)
                }
            },
        )

    result = await repository.list_by_conversation(
        conversation.id,
        test_user.id,
    )

    assert [message.id for message in result] == [
        first.id,
        second.id,
        third.id,
    ]


@pytest.mark.integration
async def test_message_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    for index in range(5):
        await repository.create(
            make_message(
                conversation.id,
                MessageRole.USER,
                f"Message {index}",
            ),
            test_user.id,
        )

    first_page = await repository.list_by_conversation(
        conversation.id,
        test_user.id,
        skip=0,
        limit=2,
    )

    second_page = await repository.list_by_conversation(
        conversation.id,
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
async def test_message_pagination_rejects_negative_skip(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    with pytest.raises(ValueError, match="skip"):
        await repository.list_by_conversation(
            conversation.id,
            test_user.id,
            skip=-1,
        )


@pytest.mark.integration
async def test_message_pagination_rejects_invalid_limit(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    with pytest.raises(ValueError, match="limit"):
        await repository.list_by_conversation(
            conversation.id,
            test_user.id,
            limit=0,
        )

    with pytest.raises(ValueError, match="limit"):
        await repository.list_by_conversation(
            conversation.id,
            test_user.id,
            limit=101,
        )


@pytest.mark.integration
async def test_list_messages_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        other_user.id,
        other_repository.id,
    )

    await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Private message",
        ),
        other_user.id,
    )

    result = await repository.list_by_conversation(
        conversation.id,
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_list_messages_for_nonexistent_conversation(
    test_database,
    test_user,
):
    repository = MessageRepository(test_database)

    result = await repository.list_by_conversation(
        ObjectId(),
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_create_message_updates_conversation_activity(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created_at = conversation.updated_at

    message = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Update the conversation activity.",
        ),
        test_user.id,
    )

    updated_conversation = await test_database["conversations"].find_one(
        {"_id": conversation.id}
    )

    assert message.id is not None
    assert updated_conversation["updated_at"] >= created_at


@pytest.mark.integration
async def test_delete_message(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Delete this message.",
        ),
        test_user.id,
    )

    deleted = await repository.delete(
        created.id,
        conversation.id,
        test_user.id,
    )

    assert deleted is True

    fetched = await repository.get_by_id(
        created.id,
        conversation.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_delete_message_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        other_user.id,
        other_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Protected message",
        ),
        other_user.id,
    )

    deleted = await repository.delete(
        created.id,
        conversation.id,
        test_user.id,
    )

    assert deleted is False

    fetched = await repository.get_by_id(
        created.id,
        conversation.id,
        other_user.id,
    )

    assert fetched is not None


@pytest.mark.integration
async def test_delete_nonexistent_message(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    deleted = await repository.delete(
        ObjectId(),
        conversation.id,
        test_user.id,
    )

    assert deleted is False


@pytest.mark.integration
async def test_delete_message_updates_conversation_activity(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    created = await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Delete and update activity.",
        ),
        test_user.id,
    )

    before_delete = await test_database["conversations"].find_one(
        {"_id": conversation.id}
    )

    deleted = await repository.delete(
        created.id,
        conversation.id,
        test_user.id,
    )

    after_delete = await test_database["conversations"].find_one(
        {"_id": conversation.id}
    )

    assert deleted is True
    assert after_delete["updated_at"] >= before_delete["updated_at"]


@pytest.mark.integration
async def test_delete_all_messages_by_conversation(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    for index in range(3):
        await repository.create(
            make_message(
                conversation.id,
                MessageRole.USER,
                f"Message {index}",
            ),
            test_user.id,
        )

    deleted_count = await repository.delete_by_conversation(
        conversation.id,
        test_user.id,
    )

    assert deleted_count == 3

    result = await repository.list_by_conversation(
        conversation.id,
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_delete_all_messages_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        other_user.id,
        other_repository.id,
    )

    await repository.create(
        make_message(
            conversation.id,
            MessageRole.USER,
            "Do not delete this.",
        ),
        other_user.id,
    )

    deleted_count = await repository.delete_by_conversation(
        conversation.id,
        test_user.id,
    )

    assert deleted_count == 0

    remaining = await repository.list_by_conversation(
        conversation.id,
        other_user.id,
    )

    assert len(remaining) == 1


@pytest.mark.integration
async def test_delete_all_messages_from_empty_conversation(
    test_database,
    test_user,
    test_repository,
):
    repository = MessageRepository(test_database)

    conversation = await create_conversation(
        test_database,
        test_user.id,
        test_repository.id,
    )

    deleted_count = await repository.delete_by_conversation(
        conversation.id,
        test_user.id,
    )

    assert deleted_count == 0


@pytest.mark.integration
async def test_message_citation_rejects_invalid_line_numbers():
    with pytest.raises(ValidationError):
        MessageCitation(
            file_id=ObjectId(),
            file_path="src/main.py",
            start_line=0,
            end_line=10,
        )

    with pytest.raises(ValidationError):
        MessageCitation(
            file_id=ObjectId(),
            file_path="src/main.py",
            start_line=1,
            end_line=0,
        )
