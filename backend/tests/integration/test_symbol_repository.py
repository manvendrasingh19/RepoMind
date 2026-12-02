import pytest
from bson import ObjectId
from pydantic import ValidationError

from app.models.symbol import SymbolKind, SymbolModel
from app.repositories.indexed_file_repository import IndexedFileRepository
from app.repositories.symbol_repository import SymbolRepository


async def create_test_file(database, repository_id, user_id, path="src/main.py"):
    files = IndexedFileRepository(database)

    return await files.create(
        __import__(
            "app.models.indexed_file",
            fromlist=["IndexedFileModel"],
        ).IndexedFileModel(
            repository_id=repository_id,
            path=path,
            language="Python",
            blob_sha="a" * 40,
            content_hash="b" * 64,
            size=1024,
        ),
        user_id,
    )


def make_symbol(repository_id, file_id, name, start_line, kind=SymbolKind.FUNCTION):
    return SymbolModel(
        repository_id=repository_id,
        file_id=file_id,
        name=name,
        qualified_name=f"module.{name}",
        kind=kind,
        signature=f"def {name}()",
        docstring=f"Documentation for {name}",
        start_line=start_line,
        end_line=start_line + 5,
    )


@pytest.mark.integration
async def test_create_symbol(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    created = await repository.create(
        make_symbol(
            test_repository.id,
            file.id,
            "calculate_total",
            10,
        ),
        test_user.id,
    )

    assert created.id is not None
    assert created.repository_id == test_repository.id
    assert created.file_id == file.id
    assert created.name == "calculate_total"
    assert created.kind == SymbolKind.FUNCTION
    assert created.signature == "def calculate_total()"


@pytest.mark.integration
async def test_create_symbol_with_optional_fields_omitted(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    created = await repository.create(
        SymbolModel(
            repository_id=test_repository.id,
            file_id=file.id,
            name="User",
            qualified_name="models.User",
            kind=SymbolKind.CLASS,
            start_line=1,
            end_line=30,
        ),
        test_user.id,
    )

    assert created.signature is None
    assert created.docstring is None


@pytest.mark.integration
async def test_create_symbol_rejects_unowned_repository(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        other_repository.id,
        other_user.id,
    )

    # The repository owner is retrieved from the fixture's owning user.
    # This test uses another user's repository and attempts access as test_user.
    with pytest.raises(PermissionError):
        await repository.create(
            make_symbol(
                other_repository.id,
                file.id,
                "private_function",
                1,
            ),
            test_user.id,
        )


@pytest.mark.integration
async def test_create_symbol_rejects_file_from_another_repository(
    test_database,
    test_user,
    test_repository,
    other_user,
    other_repository,
):
    repository = SymbolRepository(test_database)

    foreign_file = await create_test_file(
        test_database,
        other_repository.id,
        other_user.id,
    )

    with pytest.raises(PermissionError):
        await repository.create(
            make_symbol(
                test_repository.id,
                foreign_file.id,
                "invalid_symbol",
                1,
            ),
            test_user.id,
        )


@pytest.mark.integration
async def test_get_symbol_by_id(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    created = await repository.create(
        make_symbol(test_repository.id, file.id, "get_user", 5),
        test_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        test_repository.id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.name == "get_user"


@pytest.mark.integration
async def test_get_nonexistent_symbol(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    fetched = await repository.get_by_id(
        ObjectId(),
        test_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_symbol_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        other_repository.id,
        other_user.id,
    )

    created = await repository.create(
        make_symbol(other_repository.id, file.id, "secret", 1),
        other_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        other_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_list_symbols_by_file(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    symbols = [
        ("calculate", 20),
        ("User", 1),
        ("authenticate", 10),
    ]

    for name, line in symbols:
        await repository.create(
            make_symbol(test_repository.id, file.id, name, line),
            test_user.id,
        )

    result = await repository.list_by_file(
        test_repository.id,
        file.id,
        test_user.id,
    )

    assert len(result) == 3
    assert [symbol.start_line for symbol in result] == [1, 10, 20]


@pytest.mark.integration
async def test_list_symbols_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    for line in range(1, 6):
        await repository.create(
            make_symbol(
                test_repository.id,
                file.id,
                f"function_{line}",
                line,
            ),
            test_user.id,
        )

    first_page = await repository.list_by_file(
        test_repository.id,
        file.id,
        test_user.id,
        skip=0,
        limit=2,
    )

    second_page = await repository.list_by_file(
        test_repository.id,
        file.id,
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
async def test_list_symbols_rejects_invalid_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    with pytest.raises(ValueError):
        await repository.list_by_file(
            test_repository.id,
            file.id,
            test_user.id,
            skip=-1,
        )

    with pytest.raises(ValueError):
        await repository.list_by_file(
            test_repository.id,
            file.id,
            test_user.id,
            limit=0,
        )

    with pytest.raises(ValueError):
        await repository.list_by_file(
            test_repository.id,
            file.id,
            test_user.id,
            limit=501,
        )


@pytest.mark.integration
async def test_list_symbols_rejects_unauthorized_file_access(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        other_repository.id,
        other_user.id,
    )

    result = await repository.list_by_file(
        other_repository.id,
        file.id,
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_search_symbols_by_exact_name(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    for name, line in [
        ("calculate_total", 10),
        ("calculate_total", 30),
        ("calculate_average", 50),
    ]:
        await repository.create(
            make_symbol(test_repository.id, file.id, name, line),
            test_user.id,
        )

    result = await repository.search_by_name(
        test_repository.id,
        test_user.id,
        "calculate_total",
    )

    assert len(result) == 2
    assert all(item.name == "calculate_total" for item in result)
    assert [item.start_line for item in result] == [10, 30]


@pytest.mark.integration
async def test_search_symbols_with_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    for line in range(1, 5):
        await repository.create(
            make_symbol(
                test_repository.id,
                file.id,
                "shared_name",
                line,
            ),
            test_user.id,
        )

    result = await repository.search_by_name(
        test_repository.id,
        test_user.id,
        "shared_name",
        skip=1,
        limit=2,
    )

    assert len(result) == 2
    assert [item.start_line for item in result] == [2, 3]


@pytest.mark.integration
async def test_search_symbols_rejects_invalid_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    with pytest.raises(ValueError):
        await repository.search_by_name(
            test_repository.id,
            test_user.id,
            "anything",
            skip=-1,
        )

    with pytest.raises(ValueError):
        await repository.search_by_name(
            test_repository.id,
            test_user.id,
            "anything",
            limit=0,
        )

    with pytest.raises(ValueError):
        await repository.search_by_name(
            test_repository.id,
            test_user.id,
            "anything",
            limit=201,
        )


@pytest.mark.integration
async def test_search_symbols_rejects_unauthorized_repository(
    test_database,
    test_user,
    other_repository,
):
    repository = SymbolRepository(test_database)

    result = await repository.search_by_name(
        other_repository.id,
        test_user.id,
        "private_function",
    )

    assert result == []


@pytest.mark.integration
async def test_delete_symbols_by_file(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    for line in range(1, 4):
        await repository.create(
            make_symbol(
                test_repository.id,
                file.id,
                f"function_{line}",
                line,
            ),
            test_user.id,
        )

    deleted_count = await repository.delete_by_file(
        test_repository.id,
        file.id,
        test_user.id,
    )

    assert deleted_count == 3

    remaining = await repository.list_by_file(
        test_repository.id,
        file.id,
        test_user.id,
    )

    assert remaining == []


@pytest.mark.integration
async def test_delete_symbols_rejects_unauthorized_access(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        other_repository.id,
        other_user.id,
    )

    await repository.create(
        make_symbol(other_repository.id, file.id, "protected", 1),
        other_user.id,
    )

    deleted_count = await repository.delete_by_file(
        other_repository.id,
        file.id,
        test_user.id,
    )

    assert deleted_count == 0

    remaining = await repository.list_by_file(
        other_repository.id,
        file.id,
        other_user.id,
    )

    assert len(remaining) == 1


@pytest.mark.integration
async def test_delete_symbols_from_empty_file(
    test_database,
    test_user,
    test_repository,
):
    repository = SymbolRepository(test_database)

    file = await create_test_file(
        test_database,
        test_repository.id,
        test_user.id,
    )

    deleted_count = await repository.delete_by_file(
        test_repository.id,
        file.id,
        test_user.id,
    )

    assert deleted_count == 0


@pytest.mark.integration
async def test_symbol_rejects_invalid_line_numbers(
    test_repository,
):
    with pytest.raises(ValidationError):
        SymbolModel(
            repository_id=test_repository.id,
            file_id=ObjectId(),
            name="invalid",
            qualified_name="module.invalid",
            kind=SymbolKind.FUNCTION,
            start_line=0,
            end_line=5,
        )

    with pytest.raises(ValidationError):
        SymbolModel(
            repository_id=test_repository.id,
            file_id=ObjectId(),
            name="invalid",
            qualified_name="module.invalid",
            kind=SymbolKind.FUNCTION,
            start_line=10,
            end_line=0,
        )
