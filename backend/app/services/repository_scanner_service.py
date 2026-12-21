
import hashlib
import os
import stat
import subprocess
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from bson import ObjectId

from app.core.config import settings

LANGUAGE_BY_EXTENSION = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".go": "go",
    ".rs": "rust",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".mdx": "mdx",
    ".rst": "restructuredtext",
    ".xml": "xml",
    ".svg": "svg",
    ".sh": "shell",
    ".bash": "shell",
    ".sql": "sql",
    ".lock": "text",
    ".example": "text",
}

LANGUAGE_BY_FILENAME = {
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "readme": "markdown",
    "license": "text",
    "notice": "text",
    ".gitignore": "gitignore",
    ".dockerignore": "text",
    ".env.example": "dotenv",
    ".env.sample": "dotenv",
}

IGNORED_DIRECTORIES = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".next",
    ".nuxt",
    ".turbo",
    "node_modules",
    "bower_components",
    "vendor",
    "dist",
    "build",
    "out",
    "target",
    "coverage",
    "site-packages",
    ".idea",
    ".aws",
    ".ssh",
    ".gnupg",
    "Pods",
})

SENSITIVE_FILENAMES = frozenset({
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "credentials.json",
})

ALLOWED_ENV_EXAMPLES = frozenset({
    ".env.example",
    ".env.sample",
    ".env.template",
})

SENSITIVE_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*.secret",
    "*.secrets",
)
class RepositoryScanError(Exception):
    """Raised when repository discovery cannot be completed."""

@dataclass(frozen=True)
class GitTrackedFile:
    """Metadata for a file tracked in a Git commit."""

    path: str
    blob_sha: str
    mode: str


@dataclass(frozen=True)
class RepositorySnapshot:
    """A consistent Git snapshot discovered for indexing."""

    repository_id: ObjectId
    root: Path
    commit_sha: str
    files: list[GitTrackedFile]


@dataclass(frozen=True)
class ScannedRepositoryFile:
    """Metadata extracted from an eligible repository file."""

    path: str
    language: str | None
    blob_sha: str
    content_hash: str
    size: int


@dataclass(frozen=True)
class RepositoryScanResult:
    """Results and statistics from a repository scan."""

    repository_id: ObjectId
    root: Path
    commit_sha: str
    discovered_file_count: int
    files: tuple[ScannedRepositoryFile, ...]
    excluded_file_count: int
    oversized_file_count: int
    binary_file_count: int

class RepositoryScannerService:
    GIT_COMMAND_TIMEOUT_SECONDS = 30

    def __init__(self):
        self.workspace = settings.repository_workspace_dir

    @staticmethod
    def detect_language(file_path: str) -> str | None:
        """Identify a file's language using its name and extension."""

        path = PurePosixPath(file_path)
        filename = path.name.lower()

        language = LANGUAGE_BY_FILENAME.get(filename)

        if language is not None:
            return language

        return LANGUAGE_BY_EXTENSION.get(path.suffix.lower())

    @staticmethod
    def should_exclude_file(file_path: str) -> bool:
        """Identify generated, irrelevant, or sensitive repository files."""

        path = PurePosixPath(file_path)
        parts = tuple(part.lower() for part in path.parts)
        filename = path.name.lower()

        if any(
            directory.lower() in parts[:-1]
            for directory in IGNORED_DIRECTORIES
        ):
            return True

        if filename in ALLOWED_ENV_EXAMPLES:
            return False

        if filename in SENSITIVE_FILENAMES:
            return True

        return any(
            fnmatchcase(filename, pattern)
            for pattern in SENSITIVE_FILE_PATTERNS
        )

    @staticmethod
    def is_file_within_size_limit(file_path: Path) -> bool:
        """Check whether a file is within the configured size limit."""

        try:
            return (
                file_path.stat().st_size
                <= settings.repository_max_file_size_bytes
            )
        except OSError as exc:
            raise RepositoryScanError(
                "Unable to inspect repository file size."
            ) from exc

    @classmethod
    def is_binary_file(cls, file_path: Path) -> bool:
        """Detect binary files using a bounded sample."""

        try:
            with file_path.open("rb") as file:
                sample = file.read(8192)
        except OSError as exc:
            raise RepositoryScanError(
                "Unable to inspect repository file content."
            ) from exc

        return cls._is_binary_content(sample)

    @staticmethod
    def _is_binary_content(sample: bytes) -> bool:
        """Detect likely binary content from a bounded byte sample."""

        if not sample:
            return False

        if b"\0" in sample:
            return True

        non_text_bytes = sum(
            byte < 9 or 13 < byte < 32 or byte == 127
            for byte in sample
        )

        return non_text_bytes / len(sample) > 0.30

    @staticmethod
    def _git_environment() -> dict[str, str]:
        """Build a restricted environment for read-only Git commands."""

        return {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(Path.home()),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0",
            "LC_ALL": "C",
        }

    def _run_git(
        self,
        repository_root: Path,
        *arguments: str,
    ) -> bytes:
        """Execute a bounded, read-only Git command."""

        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository_root),
                    *arguments,
                ],
                check=True,
                capture_output=True,
                timeout=self.GIT_COMMAND_TIMEOUT_SECONDS,
                env=self._git_environment(),
            )
        except FileNotFoundError as exc:
            raise RepositoryScanError(
                "Git executable was not found."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise RepositoryScanError(
                "Git repository discovery timed out."
            ) from exc
        except subprocess.CalledProcessError as exc:
            error = exc.stderr.decode(
                "utf-8",
                errors="replace",
            ).strip()

            raise RepositoryScanError(
                error[:1000] or "Git repository discovery failed."
            ) from exc
        except OSError as exc:
            raise RepositoryScanError(
                "Unable to execute Git."
            ) from exc

        return result.stdout


    def get_repository_root(
        self,
        repository_id: ObjectId,
        workspace_path: Path | None = None,
    ) -> Path:
        """Resolve and validate a repository or attempt-specific workspace."""

        workspace_root = self.workspace.expanduser().resolve()
        repository_directory = workspace_root / str(repository_id)

        try:
            repository_directory = repository_directory.resolve(strict=True)

            repository_root = (
                Path(workspace_path).expanduser()
                if workspace_path is not None
                else repository_directory / "source"
            ).resolve(strict=True)

        except OSError as exc:
            raise RepositoryScanError(
                "Repository workspace does not exist."
            ) from exc

        if not repository_directory.is_relative_to(workspace_root):
            raise RepositoryScanError(
                "Repository directory resolves outside the configured workspace."
            )

        if not repository_root.is_relative_to(repository_directory):
            raise RepositoryScanError(
                "Repository workspace does not belong to the requested repository."
            )

        if not repository_root.is_dir():
            raise RepositoryScanError(
                "Repository workspace is not a directory."
            )

        git_directory = repository_root / ".git"

        if not git_directory.is_dir():
            raise RepositoryScanError(
                "Workspace does not contain a valid Git repository."
            )

        return repository_root


    @staticmethod
    def _parse_git_tree(
        output: bytes,
    ) -> list[GitTrackedFile]:
        """Parse NUL-delimited output from git ls-tree."""

        files: list[GitTrackedFile] = []

        for entry in output.split(b"\0"):
            if not entry:
                continue

            try:
                metadata, raw_path = entry.split(b"\t", 1)
                mode, object_type, blob_sha = (
                    metadata.decode("ascii").split(" ")
                )
            except (ValueError, UnicodeDecodeError) as exc:
                raise RepositoryScanError(
                    "Git returned malformed tree metadata."
                ) from exc

            # Only regular files are eligible for source discovery.
            # This excludes symbolic links and Git submodules.
            if object_type != "blob" or mode not in {
                "100644",
                "100755",
            }:
                continue

            path = os.fsdecode(raw_path)
            raw_parts = path.split("/")
            relative_path = PurePosixPath(path)

            if (
                not path
                or path.startswith("/")
                or any(part in {"", ".", ".."} for part in raw_parts)
                or not relative_path.parts
            ):
                raise RepositoryScanError(
                    "Git returned an unsafe repository path."
                )

            files.append(
                GitTrackedFile(
                    path=path,
                    blob_sha=blob_sha,
                    mode=mode,
                )
            )

        return files

    def discover_repository(
        self,
        repository_id: ObjectId,
        workspace_path: Path | None = None,
    ) -> RepositorySnapshot:
        """Discover regular tracked files at the current HEAD commit."""

        repository_root = self.get_repository_root(
            repository_id,
            workspace_path,
        )

        commit_sha = self._run_git(
            repository_root,
            "rev-parse",
            "--verify",
            "HEAD",
        ).decode("ascii").strip()

        if not commit_sha:
            raise RepositoryScanError(
                "Unable to determine repository HEAD."
            )

        tree_output = self._run_git(
            repository_root,
            "ls-tree",
            "-r",
            "-z",
            "--full-tree",
            "HEAD",
        )

        files = self._parse_git_tree(tree_output)

        if len(files) > settings.repository_max_tracked_files:
            raise RepositoryScanError(
                "Repository exceeds the configured tracked-file limit."
            )

        # Validate paths against the cloned workspace before returning them.
        for tracked_file in files:
            candidate = repository_root.joinpath(
                *PurePosixPath(tracked_file.path).parts
            )

            try:
                file_info = candidate.lstat()
                resolved_path = candidate.resolve(strict=True)
            except OSError as exc:
                raise RepositoryScanError(
                    f"Tracked file is unavailable: {tracked_file.path}"
                ) from exc

            if (
                not stat.S_ISREG(file_info.st_mode)
                or not resolved_path.is_relative_to(repository_root)
            ):
                raise RepositoryScanError(
                    f"Unsafe or invalid tracked file: {tracked_file.path}"
                )

        return RepositorySnapshot(
            repository_id=repository_id,
            root=repository_root,
            commit_sha=commit_sha,
            files=files,
        )


    def scan_repository(
        self,
        repository_id: ObjectId,
        workspace_path: Path | None = None,
    ) -> RepositoryScanResult:
        """
        Discover and inspect eligible files from a repository snapshot.

        File contents are read individually and are not retained in
        the returned result.
        """

        snapshot = self.discover_repository(
            repository_id,
            workspace_path,
        )

        scanned_files: list[ScannedRepositoryFile] = []

        excluded_count = 0
        oversized_count = 0
        binary_count = 0

        max_file_size = settings.repository_max_file_size_bytes

        for tracked_file in snapshot.files:
            relative_path = tracked_file.path

            # Filter sensitive and generated files before reading content.
            if self.should_exclude_file(relative_path):
                excluded_count += 1
                continue

            candidate = (
                snapshot.root
                / Path(*PurePosixPath(relative_path).parts)
            )

            try:
                file_info = candidate.lstat()

                if not stat.S_ISREG(file_info.st_mode):
                    raise RepositoryScanError(
                        f"Tracked path is not a regular file: {relative_path}"
                    )

                resolved_path = candidate.resolve(strict=True)

                if not resolved_path.is_relative_to(snapshot.root):
                    raise RepositoryScanError(
                        f"Tracked path escapes repository: {relative_path}"
                    )

                # Reject obviously oversized files without reading them.
                if file_info.st_size > max_file_size:
                    oversized_count += 1
                    continue

                # Read at most one byte beyond the configured size limit.
                with candidate.open("rb") as file:
                    content = file.read(max_file_size + 1)

            except RepositoryScanError:
                raise

            except OSError as exc:
                raise RepositoryScanError(
                    f"Unable to read tracked file: {relative_path}"
                ) from exc

            # Protect against files that grew after the initial stat().
            if len(content) > max_file_size:
                oversized_count += 1
                continue

            if self._is_binary_content(content[:8192]):
                binary_count += 1
                continue

            scanned_files.append(
                ScannedRepositoryFile(
                    path=relative_path,
                    language=self.detect_language(relative_path),
                    blob_sha=tracked_file.blob_sha,
                    content_hash=hashlib.sha256(content).hexdigest(),
                    size=len(content),
                )
            )

        return RepositoryScanResult(
            repository_id=snapshot.repository_id,
            root=snapshot.root,
            commit_sha=snapshot.commit_sha,
            discovered_file_count=len(snapshot.files),
            files=tuple(scanned_files),
            excluded_file_count=excluded_count,
            oversized_file_count=oversized_count,
            binary_file_count=binary_count,
        )
