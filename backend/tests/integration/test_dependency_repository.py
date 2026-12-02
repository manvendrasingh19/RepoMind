import pytest
from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from app.models.dependency import DependencyModel, DependencyType
from app.models.indexed_file import IndexedFileModel
from app.models.symbol import SymbolKind, SymbolModel
from app.repositories.dependency_repository import DependencyRepository
from app.repositories.indexed_file_repository import IndexedFileRepository
from app.repositories.symbol_repository import SymbolRepository


async def create_file(database, repository_id, user_id, path):
    repository = IndexedFileRepository(database)

    return await repository.create(
        IndexedFileModel(
            repository_id=repository_id,
            path=path,
            language="Python",
            blob_sha="a" * 40,
            content_hash="b" * 64,
            size=1024,
        ),
        user_id,
    )


async def create_symbol(
    database,
    repository_id,
    file_id,
    user_id,
    name,
    line,
):
    repository = SymbolRepository(database)

    return await repository.create(
        SymbolModel(
            repository_id=repository_id,
            file_id=file_id,
            name=name,
            qualified_name=f"module.{name}",
            kind=SymbolKind.FUNCTION,
            start_line=line,
            end_line=line + 5,
        ),
        user_id,
    )


def make_dependency(
    repository_id,
    source_symbol,
    target_symbol,
    source_file,
    target_file,
    relation=DependencyType.CALLS,
):
    return DependencyModel(
        repository_id=repository_id,
        source_symbol_id=source_symbol.id,
        target_symbol_id=target_symbol.id,
        relation=relation,
        source_file_id=source_file.id,
        target_file_id=target_file.id,
    )


async def create_graph(
    database,
    repository_id,
    user_id,
):
    source_file = await create_file(
        database, repository_id, user_id, "src/source.py"
    )
    target_file = await create_file(
        database, repository_id, user_id, "src/target.py"
    )
    third_file = await create_file(
        database, repository_id, user_id, "src/third.py"
    )

    source = await create_symbol(
        database, repository_id, source_file.id,
        user_id, "source_function", 1,
    )
    target = await create_symbol(
        database, repository_id, target_file.id,
        user_id, "target_function", 10,
    )
    third = await create_symbol(
        database, repository_id, third_file.id,
        user_id, "third_function", 20,
    )

    return {
        "source_file": source_file,
        "target_file": target_file,
        "third_file": third_file,
        "source": source,
        "target": target,
        "third": third,
    }


@pytest.mark.integration
async def test_create_dependency(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    created = await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        test_user.id,
    )

    assert created.id is not None
    assert created.repository_id == test_repository.id
    assert created.source_symbol_id == graph["source"].id
    assert created.target_symbol_id == graph["target"].id
    assert created.relation == DependencyType.CALLS


@pytest.mark.integration
async def test_create_dependency_with_different_relation_types(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    for relation in [
        DependencyType.IMPORTS,
        DependencyType.CALLS,
        DependencyType.INHERITS,
        DependencyType.IMPLEMENTS,
        DependencyType.REFERENCES,
    ]:
        created = await repository.create(
            make_dependency(
                test_repository.id,
                graph["source"],
                graph["target"],
                graph["source_file"],
                graph["target_file"],
                relation,
            ),
            test_user.id,
        )

        assert created.relation == relation


@pytest.mark.integration
async def test_create_dependency_rejects_unauthorized_repository(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, other_repository.id, other_user.id
    )

    with pytest.raises(PermissionError):
        await repository.create(
            make_dependency(
                other_repository.id,
                graph["source"],
                graph["target"],
                graph["source_file"],
                graph["target_file"],
            ),
            test_user.id,
        )


@pytest.mark.integration
async def test_create_dependency_rejects_nonexistent_source_symbol(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    dependency = make_dependency(
        test_repository.id,
        graph["source"],
        graph["target"],
        graph["source_file"],
        graph["target_file"],
    )

    dependency.source_symbol_id = ObjectId()

    with pytest.raises(ValueError, match="Source or target symbol"):
        await repository.create(dependency, test_user.id)


@pytest.mark.integration
async def test_create_dependency_rejects_nonexistent_target_symbol(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    dependency = make_dependency(
        test_repository.id,
        graph["source"],
        graph["target"],
        graph["source_file"],
        graph["target_file"],
    )

    dependency.target_symbol_id = ObjectId()

    with pytest.raises(ValueError, match="Source or target symbol"):
        await repository.create(dependency, test_user.id)


@pytest.mark.integration
async def test_create_dependency_rejects_symbol_file_mismatch(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    dependency = make_dependency(
        test_repository.id,
        graph["source"],
        graph["target"],
        graph["target_file"],
        graph["target_file"],
    )

    with pytest.raises(ValueError, match="Source or target symbol"):
        await repository.create(dependency, test_user.id)


@pytest.mark.integration
async def test_get_dependency_by_id(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    created = await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        test_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        test_repository.id,
        test_user.id,
    )

    assert fetched is not None
    assert fetched.id == created.id


@pytest.mark.integration
async def test_get_nonexistent_dependency(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)

    fetched = await repository.get_by_id(
        ObjectId(),
        test_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_get_dependency_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, other_repository.id, other_user.id
    )

    created = await repository.create(
        make_dependency(
            other_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        other_user.id,
    )

    fetched = await repository.get_by_id(
        created.id,
        other_repository.id,
        test_user.id,
    )

    assert fetched is None


@pytest.mark.integration
async def test_list_outgoing_dependencies(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    for target in [graph["target"], graph["third"]]:
        await repository.create(
            make_dependency(
                test_repository.id,
                graph["source"],
                target,
                graph["source_file"],
                graph["target_file"]
                if target == graph["target"]
                else graph["third_file"],
            ),
            test_user.id,
        )

    result = await repository.list_by_symbol(
        test_repository.id,
        graph["source"].id,
        test_user.id,
        direction="outgoing",
    )

    assert len(result) == 2
    assert all(
        item.source_symbol_id == graph["source"].id
        for item in result
    )


@pytest.mark.integration
async def test_list_incoming_dependencies(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    for source in [graph["source"], graph["third"]]:
        await repository.create(
            make_dependency(
                test_repository.id,
                source,
                graph["target"],
                graph["source_file"]
                if source == graph["source"]
                else graph["third_file"],
                graph["target_file"],
            ),
            test_user.id,
        )

    result = await repository.list_by_symbol(
        test_repository.id,
        graph["target"].id,
        test_user.id,
        direction="incoming",
    )

    assert len(result) == 2
    assert all(
        item.target_symbol_id == graph["target"].id
        for item in result
    )


@pytest.mark.integration
async def test_list_bidirectional_dependencies(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        test_user.id,
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["third"],
            graph["source"],
            graph["third_file"],
            graph["source_file"],
        ),
        test_user.id,
    )

    result = await repository.list_by_symbol(
        test_repository.id,
        graph["source"].id,
        test_user.id,
        direction="both",
    )

    assert len(result) == 2


@pytest.mark.integration
async def test_list_dependencies_rejects_invalid_direction(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)

    with pytest.raises(ValueError, match="Direction"):
        await repository.list_by_symbol(
            test_repository.id,
            ObjectId(),
            test_user.id,
            direction="sideways",
        )


@pytest.mark.integration
async def test_list_dependencies_rejects_invalid_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)

    with pytest.raises(ValueError):
        await repository.list_by_symbol(
            test_repository.id,
            ObjectId(),
            test_user.id,
            skip=-1,
        )

    with pytest.raises(ValueError):
        await repository.list_by_symbol(
            test_repository.id,
            ObjectId(),
            test_user.id,
            limit=0,
        )

    with pytest.raises(ValueError):
        await repository.list_by_symbol(
            test_repository.id,
            ObjectId(),
            test_user.id,
            limit=501,
        )


@pytest.mark.integration
async def test_list_dependencies_for_nonexistent_symbol(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)

    result = await repository.list_by_symbol(
        test_repository.id,
        ObjectId(),
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_list_dependencies_rejects_unauthorized_user(
    test_database,
    test_user,
    other_repository,
):
    repository = DependencyRepository(test_database)

    result = await repository.list_by_symbol(
        other_repository.id,
        ObjectId(),
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_list_dependencies_by_file(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        test_user.id,
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["third"],
            graph["source_file"],
            graph["third_file"],
        ),
        test_user.id,
    )

    result = await repository.list_by_file(
        test_repository.id,
        graph["source_file"].id,
        test_user.id,
    )

    assert len(result) == 2


@pytest.mark.integration
async def test_list_dependencies_by_file_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = DependencyRepository(test_database)

    file = await create_file(
        test_database,
        other_repository.id,
        other_user.id,
        "private.py",
    )

    result = await repository.list_by_file(
        other_repository.id,
        file.id,
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_list_dependencies_by_repository(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    for target, target_file in [
        (graph["target"], graph["target_file"]),
        (graph["third"], graph["third_file"]),
    ]:
        await repository.create(
            make_dependency(
                test_repository.id,
                graph["source"],
                target,
                graph["source_file"],
                target_file,
            ),
            test_user.id,
        )

    result = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
    )

    assert len(result) == 2


@pytest.mark.integration
async def test_list_dependencies_by_repository_pagination(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        test_user.id,
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["third"],
            graph["source"],
            graph["third_file"],
            graph["source_file"],
        ),
        test_user.id,
    )

    result = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
        skip=1,
        limit=1,
    )

    assert len(result) == 1


@pytest.mark.integration
async def test_list_dependencies_by_repository_rejects_unauthorized_user(
    test_database,
    test_user,
    other_repository,
):
    repository = DependencyRepository(test_database)

    result = await repository.list_by_repository(
        other_repository.id,
        test_user.id,
    )

    assert result == []


@pytest.mark.integration
async def test_delete_dependencies_by_symbol(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    first = await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        test_user.id,
    )

    second = await repository.create(
        make_dependency(
            test_repository.id,
            graph["third"],
            graph["source"],
            graph["third_file"],
            graph["source_file"],
        ),
        test_user.id,
    )

    deleted_count = await repository.delete_by_symbol(
        test_repository.id,
        graph["source"].id,
        test_user.id,
    )

    assert deleted_count == 2

    remaining = await repository.get_by_id(
        first.id,
        test_repository.id,
        test_user.id,
    )

    assert remaining is None

    remaining = await repository.get_by_id(
        second.id,
        test_repository.id,
        test_user.id,
    )

    assert remaining is None


@pytest.mark.integration
async def test_delete_dependencies_by_nonexistent_symbol(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)

    deleted_count = await repository.delete_by_symbol(
        test_repository.id,
        ObjectId(),
        test_user.id,
    )

    assert deleted_count == 0


@pytest.mark.integration
async def test_delete_dependencies_by_file(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        test_user.id,
    )

    await repository.create(
        make_dependency(
            test_repository.id,
            graph["source"],
            graph["third"],
            graph["source_file"],
            graph["third_file"],
        ),
        test_user.id,
    )

    deleted_count = await repository.delete_by_file(
        test_repository.id,
        graph["source_file"].id,
        test_user.id,
    )

    assert deleted_count == 2

    remaining = await repository.list_by_repository(
        test_repository.id,
        test_user.id,
    )

    assert remaining == []


@pytest.mark.integration
async def test_delete_dependencies_by_file_rejects_unauthorized_user(
    test_database,
    test_user,
    other_user,
    other_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, other_repository.id, other_user.id
    )

    await repository.create(
        make_dependency(
            other_repository.id,
            graph["source"],
            graph["target"],
            graph["source_file"],
            graph["target_file"],
        ),
        other_user.id,
    )

    deleted_count = await repository.delete_by_file(
        other_repository.id,
        graph["source_file"].id,
        test_user.id,
    )

    assert deleted_count == 0


@pytest.mark.integration
async def test_duplicate_dependency_rejected(
    test_database,
    test_user,
    test_repository,
):
    repository = DependencyRepository(test_database)
    graph = await create_graph(
        test_database, test_repository.id, test_user.id
    )

    dependency = make_dependency(
        test_repository.id,
        graph["source"],
        graph["target"],
        graph["source_file"],
        graph["target_file"],
    )

    await repository.create(dependency, test_user.id)

    with pytest.raises(DuplicateKeyError):
        await repository.create(dependency, test_user.id)
