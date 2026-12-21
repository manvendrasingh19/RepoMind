import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.core.config import settings
from app.services.repository_indexing_service import RepositoryIndexingService
from app.services.repository_scanner_service import (
    GitTrackedFile,
    RepositoryScanError,
    RepositoryScannerService,
)

pytestmark = pytest.mark.unit


def _git(repository_root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(repository_root), *arguments],
        check=True,
        capture_output=True,
        text=True,
    )


def _create_git_repository(
    workspace: Path,
    repository_id: ObjectId,
    files: dict[str, bytes],
) -> Path:
    repository_root = workspace / str(repository_id) / "source"
    repository_root.mkdir(parents=True)

    subprocess.run(
        ["git", "init", "-q", str(repository_root)],
        check=True,
        capture_output=True,
    )
    _git(repository_root, "config", "user.name", "RepoMind Tests")
    _git(repository_root, "config", "user.email", "tests@repomind.invalid")

    for relative_path, content in files.items():
        path = repository_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    _git(repository_root, "add", "--all")
    _git(repository_root, "commit", "-q", "-m", "test fixture")
    return repository_root


def test_parse_git_tree_keeps_regular_blobs_and_ignores_links_and_submodules():
    tree = (
        b"100644 blob abc123\tsrc/main.py\0"
        b"100755 blob def456\tbin/run.sh\0"
        b"120000 blob linksha\tlinked.py\0"
        b"160000 commit subsha\tvendor/submodule\0"
    )

    files = RepositoryScannerService._parse_git_tree(tree)

    assert files == [
        GitTrackedFile(
            path="src/main.py",
            blob_sha="abc123",
            mode="100644",
        ),
        GitTrackedFile(
            path="bin/run.sh",
            blob_sha="def456",
            mode="100755",
        ),
    ]


@pytest.mark.parametrize(
    "entry",
    [
        b"100644 blob abc123\t../outside.py\0",
        b"100644 blob abc123\t/absolute.py\0",
        b"100644 blob abc123\tsrc/./main.py\0",
        b"this-is-not-valid-git-tree-output\0",
    ],
)
def test_parse_git_tree_rejects_malformed_or_unsafe_entries(entry):
    with pytest.raises(RepositoryScanError):
        RepositoryScannerService._parse_git_tree(entry)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".env", True),
        (".env.production", True),
        ("config/service.pem", True),
        ("keys/private.key", True),
        ("node_modules/package/index.js", True),
        (".venv/lib/site.py", True),
        (".env.example", False),
        ("src/main.py", False),
    ],
)
def test_sensitive_and_generated_path_filter(path, expected):
    assert RepositoryScannerService.should_exclude_file(path) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("main.py", "python"),
        ("component.tsx", "typescript"),
        ("Main.java", "java"),
        ("Dockerfile", "dockerfile"),
        ("README.md", "markdown"),
        ("unknown.extension", None),
    ],
)
def test_language_detection(path, expected):
    assert RepositoryScannerService.detect_language(path) == expected


def test_binary_detection_uses_nul_and_non_text_bytes():
    assert RepositoryScannerService._is_binary_content(b"\x00\x01\x02")
    assert RepositoryScannerService._is_binary_content(bytes(range(1, 32)) * 4)
    assert not RepositoryScannerService._is_binary_content(b"print('hello world')\n")
    assert not RepositoryScannerService._is_binary_content(b"")


def test_scan_repository_filters_sensitive_oversized_and_binary_files(
    tmp_path,
    monkeypatch,
):
    repository_id = ObjectId()
    workspace = tmp_path / "workspaces"
    monkeypatch.setattr(settings, "repository_workspace_dir", workspace)
    monkeypatch.setattr(settings, "repository_max_file_size_bytes", 32)

    repository_root = _create_git_repository(
        workspace,
        repository_id,
        {
            "src/main.py": b"print('hello')\n",
            ".env": b"SECRET=must-not-be-indexed\n",
            ".env.example": b"KEY=example\n",
            "node_modules/lib/index.js": b"module.exports = 1;\n",
            "large.txt": b"x" * 64,
            "assets/image.bin": b"\x00\x01\x02\x03",
        },
    )

    result = RepositoryScannerService().scan_repository(repository_id)

    paths = {item.path for item in result.files}
    assert paths == {"src/main.py", ".env.example"}
    assert result.discovered_file_count == 6
    assert result.excluded_file_count == 2
    assert result.oversized_file_count == 1
    assert result.binary_file_count == 1

    main_file = next(item for item in result.files if item.path == "src/main.py")
    assert main_file.language == "python"
    assert main_file.size == len(b"print('hello')\n")
    assert main_file.content_hash == hashlib.sha256(b"print('hello')\n").hexdigest()
    assert repository_root.is_dir()


def test_scan_repository_enforces_tracked_file_limit(tmp_path, monkeypatch):
    repository_id = ObjectId()
    workspace = tmp_path / "workspaces"
    monkeypatch.setattr(settings, "repository_workspace_dir", workspace)
    monkeypatch.setattr(settings, "repository_max_tracked_files", 1)

    _create_git_repository(
        workspace,
        repository_id,
        {
            "one.py": b"pass\n",
            "two.py": b"pass\n",
        },
    )

    with pytest.raises(RepositoryScanError, match="tracked-file limit"):
        RepositoryScannerService().scan_repository(repository_id)


def test_scan_repository_does_not_index_tracked_symlinks(
    tmp_path,
    monkeypatch,
):
    repository_id = ObjectId()
    workspace = tmp_path / "workspaces"
    monkeypatch.setattr(settings, "repository_workspace_dir", workspace)

    repository_root = _create_git_repository(
        workspace,
        repository_id,
        {"src/main.py": b"pass\n"},
    )

    outside_file = tmp_path / "outside.py"
    outside_file.write_text("print('outside')\n", encoding="utf-8")
    link = repository_root / "src" / "outside.py"

    try:
        link.symlink_to(outside_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available on this platform.")

    _git(repository_root, "add", "src/outside.py")
    _git(repository_root, "commit", "-q", "-m", "add symlink")

    result = RepositoryScannerService().scan_repository(repository_id)

    assert {item.path for item in result.files} == {"src/main.py"}
    assert all(item.path != "src/outside.py" for item in result.files)


def test_read_scanned_source_returns_verified_content(tmp_path):
    content = b"def greet():\n    return 'hello'\n"
    source = tmp_path / "src" / "main.py"
    source.parent.mkdir()
    source.write_bytes(content)
    scan = SimpleNamespace(root=tmp_path)

    actual = RepositoryIndexingService._read_scanned_source(
        scan=scan,
        file_path="src/main.py",
        expected_content_hash=hashlib.sha256(content).hexdigest(),
        expected_size=len(content),
    )

    assert actual == content


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "../outside.py",
        "/etc/passwd",
        "",
    ],
)
def test_read_scanned_source_rejects_unsafe_relative_paths(
    tmp_path,
    unsafe_path,
):
    with pytest.raises(ValueError, match="Invalid repository-relative"):
        RepositoryIndexingService._read_scanned_source(
            scan=SimpleNamespace(root=tmp_path),
            file_path=unsafe_path,
            expected_content_hash="0" * 64,
            expected_size=0,
        )


def test_read_scanned_source_rejects_hash_mismatch(tmp_path):
    source = tmp_path / "main.py"
    source.write_bytes(b"actual content")

    with pytest.raises(ValueError, match="content changed"):
        RepositoryIndexingService._read_scanned_source(
            scan=SimpleNamespace(root=tmp_path),
            file_path="main.py",
            expected_content_hash="0" * 64,
            expected_size=len(b"actual content"),
        )


def test_read_scanned_source_rejects_size_mismatch(tmp_path):
    source = tmp_path / "main.py"
    source.write_bytes(b"actual content")

    with pytest.raises(ValueError, match="size changed"):
        RepositoryIndexingService._read_scanned_source(
            scan=SimpleNamespace(root=tmp_path),
            file_path="main.py",
            expected_content_hash=hashlib.sha256(b"actual content").hexdigest(),
            expected_size=1,
        )


def test_read_scanned_source_rejects_symlink_escape(tmp_path):
    repository_root = tmp_path / "repository"
    repository_root.mkdir()
    outside_file = tmp_path / "outside.py"
    outside_file.write_text("pass\n", encoding="utf-8")

    link = repository_root / "linked.py"
    try:
        link.symlink_to(outside_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available on this platform.")

    with pytest.raises(ValueError, match="regular file|escapes"):
        RepositoryIndexingService._read_scanned_source(
            scan=SimpleNamespace(root=repository_root),
            file_path="linked.py",
            expected_content_hash=hashlib.sha256(b"pass\n").hexdigest(),
            expected_size=len(b"pass\n"),
        )


def test_read_scanned_source_enforces_configured_size_limit(
    tmp_path,
    monkeypatch,
):
    content = b"12345"
    (tmp_path / "main.py").write_bytes(content)
    monkeypatch.setattr(settings, "repository_max_file_size_bytes", 4)

    with pytest.raises(ValueError, match="configured size limit"):
        RepositoryIndexingService._read_scanned_source(
            scan=SimpleNamespace(root=tmp_path),
            file_path="main.py",
            expected_content_hash=hashlib.sha256(content).hexdigest(),
            expected_size=len(content),
        )


def test_scan_repository_uses_explicit_attempt_workspace(
    tmp_path,
    monkeypatch,
):
    repository_id = ObjectId()
    attempt_id = "b" * 32
    workspace = tmp_path / "workspaces"

    monkeypatch.setattr(settings, "repository_workspace_dir", workspace)

    repository_root = (
        workspace
        / str(repository_id)
        / "attempts"
        / attempt_id
        / "source"
    )
    repository_root.mkdir(parents=True)

    subprocess.run(
        ["git", "init", "-q", str(repository_root)],
        check=True,
        capture_output=True,
    )

    _git(repository_root, "config", "user.name", "RepoMind Tests")
    _git(repository_root, "config", "user.email", "tests@repomind.invalid")

    source_file = repository_root / "src" / "main.py"
    source_file.parent.mkdir()
    source_file.write_text("print('attempt workspace')\n")

    _git(repository_root, "add", "--all")
    _git(repository_root, "commit", "-q", "-m", "attempt fixture")

    result = RepositoryScannerService().scan_repository(
        repository_id,
        workspace_path=repository_root,
    )

    assert result.root == repository_root.resolve()
    assert {item.path for item in result.files} == {"src/main.py"}


def test_scan_repository_rejects_workspace_symlink_escape(
    tmp_path,
    monkeypatch,
):
    repository_id = ObjectId()
    attempt_id = "c" * 32
    workspace = tmp_path / "workspaces"

    monkeypatch.setattr(settings, "repository_workspace_dir", workspace)

    repository_directory = workspace / str(repository_id)
    attempt_directory = (
        repository_directory / "attempts" / attempt_id
    )
    attempt_directory.mkdir(parents=True)

    outside_directory = tmp_path / "outside"
    outside_directory.mkdir()

    try:
        (attempt_directory / "source").symlink_to(
            outside_directory,
            target_is_directory=True,
        )
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available on this platform.")

    with pytest.raises(
        RepositoryScanError,
        match="does not belong to the requested repository",
    ):
        RepositoryScannerService().scan_repository(
            repository_id,
            workspace_path=attempt_directory / "source",
        )
