from pathlib import Path

import pytest
from bson import ObjectId

from app.core.config import settings
from app.services.git_clone_service import GitCloneError, GitCloneService

pytestmark = pytest.mark.unit


class FakeGitProcess:
    returncode = 0

    async def communicate(self):
        return b"", b""


async def fake_create_subprocess_exec(*args, **kwargs):
    destination = Path(args[-1])
    (destination / ".git").mkdir(parents=True)
    return FakeGitProcess()


@pytest.mark.asyncio
async def test_clone_repository_uses_attempt_specific_workspace(
    tmp_path,
    monkeypatch,
):
    workspace = tmp_path / "workspaces"
    repository_id = ObjectId()
    attempt_id = "a" * 32

    legacy_workspace = workspace / str(repository_id) / "source"
    legacy_workspace.mkdir(parents=True)
    marker = legacy_workspace / "preserve.txt"
    marker.write_text("Existing workspace must remain untouched.")

    monkeypatch.setattr(
        settings,
        "repository_workspace_dir",
        workspace,
    )

    monkeypatch.setattr(
        "app.services.git_clone_service.asyncio.create_subprocess_exec",
        fake_create_subprocess_exec,
    )

    service = GitCloneService()

    result = await service.clone_repository(
        repository_id=repository_id,
        repository_url="https://github.com/example/project",
        access_token="test-token",
        attempt_id=attempt_id,
    )

    expected = workspace / str(repository_id) / "attempts" / attempt_id / "source"

    assert result == expected
    assert (result / ".git").is_dir()
    assert marker.read_text() == "Existing workspace must remain untouched."
    assert legacy_workspace.is_dir()


@pytest.mark.asyncio
async def test_clone_repository_rejects_invalid_attempt_id(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(
        settings,
        "repository_workspace_dir",
        tmp_path / "workspaces",
    )

    service = GitCloneService()

    with pytest.raises(GitCloneError, match="attempt ID"):
        await service.clone_repository(
            repository_id=ObjectId(),
            repository_url="https://github.com/example/project",
            access_token="test-token",
            attempt_id="../unsafe",
        )
