import os
import time
from urllib.parse import urlparse

import pytest_asyncio
from pymongo import AsyncMongoClient

from app.db.indexes import initialize_indexes
from app.models.repository import RepositoryModel
from app.models.user import UserModel
from app.repositories.repository_repository import RepositoryRepository
from app.repositories.user_repository import UserRepository


@pytest_asyncio.fixture
async def mongo_client():
    uri = os.getenv(
        "MONGODB_TEST_URI",
        "mongodb://localhost:27018/repomind_test",
    )

    parsed_uri = urlparse(uri)
    database_name = parsed_uri.path.lstrip("/").split("/")[0]

    if database_name != "repomind_test":
        raise RuntimeError(
            "Integration tests must use the dedicated "
            "'repomind_test' database. Check MONGODB_TEST_URI."
        )

    client = AsyncMongoClient(
        uri,
        serverSelectionTimeoutMS=5000,
        maxPoolSize=10,
    )

    try:
        await client.admin.command("ping")
        yield client
    finally:
        await client.drop_database("repomind_test")
        await client.close()


@pytest_asyncio.fixture
async def test_database(mongo_client):
    database = mongo_client["repomind_test"]

    await initialize_indexes(database)

    return database


@pytest_asyncio.fixture
async def test_user(test_database):
    repository = UserRepository(test_database)
    unique_id = time.time_ns()

    return await repository.create(
        UserModel(
            github_id=unique_id,
            username=f"pytest-user-{unique_id}",
        )
    )


@pytest_asyncio.fixture
async def other_user(test_database):
    repository = UserRepository(test_database)
    unique_id = time.time_ns()

    return await repository.create(
        UserModel(
            github_id=unique_id,
            username=f"pytest-other-user-{unique_id}",
        )
    )


@pytest_asyncio.fixture
async def test_repository(test_database, test_user):
    repository = RepositoryRepository(test_database)
    unique_id = time.time_ns()

    return await repository.create(
        RepositoryModel(
            user_id=test_user.id,
            github_repo_id=unique_id,
            full_name=f"pytest-user/repository-{unique_id}",
            owner="pytest-user",
            name=f"repository-{unique_id}",
            html_url=f"https://github.com/pytest-user/repository-{unique_id}",
        )
    )


@pytest_asyncio.fixture
async def other_repository(test_database, other_user):
    repository = RepositoryRepository(test_database)
    unique_id = time.time_ns()

    return await repository.create(
        RepositoryModel(
            user_id=other_user.id,
            github_repo_id=unique_id,
            full_name=f"pytest-other/repository-{unique_id}",
            owner="pytest-other",
            name=f"repository-{unique_id}",
            html_url=f"https://github.com/pytest-other/repository-{unique_id}",
        )
    )
