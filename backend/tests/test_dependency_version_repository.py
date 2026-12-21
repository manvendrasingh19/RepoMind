import pytest
from bson import ObjectId

from app.repositories.dependency_version_repository import (
    DependencyVersionRepository,
)

pytestmark = pytest.mark.unit


class FakeCursor:
    def __init__(self, documents):
        self.documents = documents
        self.sort_fields = None
        self.limit_value = None

    def sort(self, fields):
        self.sort_fields = fields
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    async def to_list(self, length):
        return self.documents[:length]


class FakeCollection:
    def __init__(self, documents=None, find_one_result=None):
        self.documents = documents or []
        self.find_one_result = find_one_result
        self.find_one_calls = []
        self.find_calls = []
        self.cursor = None

    async def find_one(self, query, projection=None):
        self.find_one_calls.append((query, projection))
        return self.find_one_result

    def find(self, query):
        self.find_calls.append(query)
        self.cursor = FakeCursor(self.documents)
        return self.cursor


def make_repository(documents=None, allowed=True):
    repository = DependencyVersionRepository.__new__(
        DependencyVersionRepository
    )

    repository.collection = FakeCollection(documents)
    repository.snapshots = FakeCollection(
        find_one_result={"_id": ObjectId()} if allowed else None
    )
    repository.repositories = FakeCollection(
        find_one_result={"_id": ObjectId()} if allowed else None
    )

    return repository


def make_call(source_id, target_id, repository_id, scan_id):
    return {
        "_id": ObjectId(),
        "repository_id": repository_id,
        "scan_id": scan_id,
        "source_symbol_version_id": source_id,
        "target_symbol_version_id": target_id,
        "relation": "calls",
        "source_file_version_id": ObjectId(),
        "target_file_version_id": ObjectId(),
    }


async def test_list_calls_from_symbols_filters_and_validates_scope():
    repository_id = ObjectId()
    scan_id = ObjectId()
    user_id = ObjectId()
    source_id = ObjectId()
    target_id = ObjectId()

    valid = make_call(source_id, target_id, repository_id, scan_id)

    wrong_source = make_call(
        ObjectId(), ObjectId(), repository_id, scan_id
    )

    repository = make_repository([valid, wrong_source])

    results = await repository.list_calls_from_symbols(
        repository_id=repository_id,
        scan_id=scan_id,
        user_id=user_id,
        source_symbol_ids=[source_id],
        limit=10,
    )

    assert len(results) == 1
    assert results[0].source_symbol_version_id == source_id
    assert results[0].target_symbol_version_id == target_id
    assert results[0].relation == "calls"

    assert repository.collection.find_calls == [{
        "repository_id": repository_id,
        "scan_id": scan_id,
        "source_symbol_version_id": {"$in": [source_id]},
        "relation": "calls",
    }]

    assert repository.collection.cursor.limit_value == 10

    assert repository.snapshots.find_one_calls[0][0] == {
        "_id": scan_id,
        "repository_id": repository_id,
        "requested_by": user_id,
    }

    assert repository.repositories.find_one_calls[0][0] == {
        "_id": repository_id,
        "user_id": user_id,
    }


async def test_list_calls_from_symbols_returns_empty_for_empty_input():
    repository = make_repository()

    results = await repository.list_calls_from_symbols(
        repository_id=ObjectId(),
        scan_id=ObjectId(),
        user_id=ObjectId(),
        source_symbol_ids=[],
    )

    assert results == []
    assert repository.collection.find_calls == []
    assert repository.snapshots.find_one_calls == []


async def test_list_calls_from_symbols_rejects_unauthorized_snapshot():
    repository = make_repository(allowed=False)

    with pytest.raises(PermissionError):
        await repository.list_calls_from_symbols(
            repository_id=ObjectId(),
            scan_id=ObjectId(),
            user_id=ObjectId(),
            source_symbol_ids=[ObjectId()],
        )

    assert repository.collection.find_calls == []


@pytest.mark.parametrize(
    ("symbol_ids", "limit", "error"),
    [
        ([ObjectId()], 0, "between 1 and 100"),
        ([ObjectId()], 101, "between 1 and 100"),
        (["not-an-object-id"], 10, "BSON ObjectId"),
        ([ObjectId() for _ in range(33)], 10, "At most 32"),
    ],
)
async def test_list_calls_from_symbols_rejects_invalid_parameters(
    symbol_ids,
    limit,
    error,
):
    repository = make_repository()

    with pytest.raises(ValueError, match=error):
        await repository.list_calls_from_symbols(
            repository_id=ObjectId(),
            scan_id=ObjectId(),
            user_id=ObjectId(),
            source_symbol_ids=symbol_ids,
            limit=limit,
        )

    assert repository.collection.find_calls == []
