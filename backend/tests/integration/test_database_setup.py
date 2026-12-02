import pytest


@pytest.mark.integration
async def test_mongodb_connection(test_database):
    result = await test_database.command("ping")

    assert result["ok"] == 1


@pytest.mark.integration
async def test_application_indexes_initialized(test_database):
    expected_collections = {
        "users",
        "repositories",
        "indexed_files",
        "symbols",
        "dependencies",
        "conversations",
        "messages",
        "indexing_jobs",
    }

    collections = set(await test_database.list_collection_names())

    assert expected_collections.issubset(collections)

    cursor = await test_database["repositories"].list_indexes()
    repository_indexes = await cursor.to_list(length=None)

    index_names = {index["name"] for index in repository_indexes}

    assert "idx_repositories_user_github_repo_unique" in index_names
