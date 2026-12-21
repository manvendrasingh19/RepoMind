import asyncio
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from bson import ObjectId

from app.core.config import settings


class GitCloneError(Exception):
    """Raised when a repository cannot be cloned."""


class GitCloneService:
    CLONE_TIMEOUT_SECONDS = 600

    def __init__(self):
        self.workspace = settings.repository_workspace_dir

    @staticmethod
    def _validate_github_url(repository_url: str) -> str:
        """Validate and normalize a GitHub repository URL."""

        try:
            parsed = urlsplit(repository_url)
        except ValueError as exc:
            raise GitCloneError("Invalid repository URL.") from exc

        if (
            parsed.scheme != "https"
            or parsed.hostname != "github.com"
            or parsed.port is not None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise GitCloneError("Only HTTPS GitHub repository URLs are allowed.")

        parts = parsed.path.strip("/").split("/")

        if len(parts) != 2:
            raise GitCloneError("Invalid GitHub repository URL.")

        owner, repository = parts
        repository = repository.removesuffix(".git")

        if (
            not owner
            or not repository
            or owner in {".", ".."}
            or repository in {".", ".."}
        ):
            raise GitCloneError("Invalid GitHub repository URL.")

        return f"https://github.com/{owner}/{repository}.git"

    @staticmethod
    def _validate_branch(branch: str) -> str:
        """Validate a branch name using Git's reference rules."""

        if not isinstance(branch, str) or not branch:
            raise GitCloneError("Repository branch is missing.")

        if branch.startswith(("-", "@{-")):
            raise GitCloneError("Invalid repository branch name.")

        try:
            result = subprocess.run(
                [
                    "git",
                    "check-ref-format",
                    f"refs/heads/{branch}",
                ],
                capture_output=True,
                timeout=5,
                check=False,
                env={
                    "PATH": os.environ.get("PATH", os.defpath),
                    "HOME": str(Path.home()),
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                },
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitCloneError(
                "Unable to validate repository branch."
            ) from exc

        if result.returncode != 0:
            raise GitCloneError("Invalid repository branch name.")

        return branch

    @staticmethod
    def _run_local_git(
        repository_root: Path,
        *arguments: str,
    ) -> str:
        """Execute a bounded, read-only Git inspection command."""

        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository_root),
                    *arguments,
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
                env={
                    "PATH": os.environ.get("PATH", os.defpath),
                    "HOME": str(Path.home()),
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_OPTIONAL_LOCKS": "0",
                    "LC_ALL": "C",
                },
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise GitCloneError(
                "Unable to inspect existing repository workspace."
            ) from exc

        if result.returncode != 0:
            raise GitCloneError(
                "Existing repository workspace failed Git validation."
            )

        return result.stdout.strip()

    @staticmethod
    def _authenticated_git_environment(
        askpass: Path,
        access_token: str,
    ) -> dict[str, str]:
        """Build a restricted environment for authenticated Git commands."""

        environment = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(Path.home()),
            "GIT_ASKPASS": str(askpass),
            "GIT_ASKPASS_REQUIRE": "force",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GITHUB_TOKEN": access_token,
        }

        allowed_environment = {
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "no_proxy",
            "ssl_cert_file",
            "ssl_cert_dir",
        }

        for key, value in os.environ.items():
            if key.lower() in allowed_environment:
                environment[key] = value

        return environment


    async def _run_authenticated_git(
        self,
        repository_root: Path,
        access_token: str,
        *arguments: str,
    ) -> str:
        """Execute an authenticated Git command securely."""

        if not access_token:
            raise GitCloneError("GitHub access token is missing.")

        with tempfile.TemporaryDirectory(
            prefix="repomind-git-auth-"
        ) as temporary_directory:
            askpass = Path(temporary_directory) / "askpass.sh"

            askpass.write_text(
                "#!/bin/sh\n"
                'case "$1" in\n'
                '  *Username*) printf "%s\\n" "x-access-token" ;;\n'
                '  *) printf "%s\\n" "$GITHUB_TOKEN" ;;\n'
                "esac\n",
                encoding="utf-8",
            )
            askpass.chmod(0o700)

            environment = self._authenticated_git_environment(
                askpass,
                access_token,
            )

            process = await asyncio.create_subprocess_exec(
                "git",
                "-C",
                str(repository_root),
                "-c",
                "credential.helper=",
                *arguments,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=environment,
                start_new_session=True,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=self.CLONE_TIMEOUT_SECONDS,
                )
            except TimeoutError as exc:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

                try:
                    await asyncio.wait_for(
                        process.communicate(),
                        timeout=5,
                    )
                except TimeoutError:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

                    await process.communicate()

                raise GitCloneError(
                    "Authenticated Git operation timed out."
                ) from exc

            if process.returncode != 0:
                error = stderr.decode(
                    "utf-8",
                    errors="replace",
                ).strip()

                error = error.replace(
                    access_token,
                    "[REDACTED]",
                )

                raise GitCloneError(
                    error[:1000] or "Authenticated Git operation failed."
                )

            return stdout.decode(
                "utf-8",
                errors="replace",
            ).strip()

    def validate_existing_workspace(
        self,
        repository_id: ObjectId,
        repository_url: str,
        branch: str,
    ) -> Path:
        """Validate an existing clone before allowing workspace reuse."""

        expected_url = self._validate_github_url(repository_url)
        branch = self._validate_branch(branch)

        workspace_root = (
            self.workspace.expanduser().resolve()
        )

        destination = (
            workspace_root / str(repository_id) / "source"
        )

        try:
            repository_root = destination.resolve(strict=True)
        except OSError as exc:
            raise GitCloneError(
                "Existing repository workspace was not found."
            ) from exc

        if not repository_root.is_relative_to(workspace_root):
            raise GitCloneError(
                "Repository workspace resolves outside the configured directory."
            )

        if not repository_root.is_dir():
            raise GitCloneError(
                "Repository workspace is not a directory."
            )

        git_directory = repository_root / ".git"

        if not git_directory.is_dir():
            raise GitCloneError(
                "Repository workspace has invalid Git metadata."
            )

        actual_root = Path(
            self._run_local_git(
                repository_root,
                "rev-parse",
                "--show-toplevel",
            )
        ).resolve()

        if actual_root != repository_root:
            raise GitCloneError(
                "Git repository root does not match the expected workspace."
            )

        origin = self._run_local_git(
            repository_root,
            "remote",
            "get-url",
            "origin",
        )

        try:
            actual_origin = self._validate_github_url(origin)
        except GitCloneError as exc:
            raise GitCloneError(
                "Existing workspace has an invalid GitHub origin."
            ) from exc

        if actual_origin != expected_url:
            raise GitCloneError(
                "Existing workspace belongs to a different repository."
            )

        current_branch = self._run_local_git(
            repository_root,
            "symbolic-ref",
            "--short",
            "HEAD",
        )

        if current_branch != branch:
            raise GitCloneError(
                "Existing workspace is on an unexpected branch."
            )

        working_tree = self._run_local_git(
            repository_root,
            "status",
            "--porcelain",
            "--untracked-files=all",
            "--ignored",
        )

        if working_tree:
            raise GitCloneError(
                "Existing repository workspace contains local changes "
                "or untracked files."
            )

        return repository_root


    async def synchronize_repository(
        self,
        repository_id: ObjectId,
        repository_url: str,
        access_token: str,
        branch: str = "main",
    ) -> Path:
        """Safely synchronize an existing clone with its GitHub branch."""

        if not access_token:
            raise GitCloneError("GitHub access token is missing.")

        branch = self._validate_branch(branch)

        repository_root = self.validate_existing_workspace(
            repository_id=repository_id,
            repository_url=repository_url,
            branch=branch,
        )

        tracking_ref = f"refs/remotes/origin/{branch}"
        branch_refspec = f"refs/heads/{branch}:{tracking_ref}"

        # Fetch the latest branch without embedding credentials in the URL.
        await self._run_authenticated_git(
            repository_root,
            access_token,
            "fetch",
            "--no-tags",
            "origin",
            branch_refspec,
        )

        # Update the local branch only when a fast-forward is possible.
        await self._run_authenticated_git(
            repository_root,
            access_token,
            "merge",
            "--ff-only",
            tracking_ref,
        )

        return repository_root

    async def clone_repository(
        self,
        repository_id: ObjectId,
        repository_url: str,
        access_token: str,
        branch: str = "main",
        attempt_id: str | None = None,
    ) -> Path:
        """Clone a GitHub repository into an isolated indexing workspace."""

        if not access_token:
            raise GitCloneError("GitHub access token is missing.")

        clone_url = self._validate_github_url(repository_url)
        branch = self._validate_branch(branch)

        if (
            attempt_id is not None
            and re.fullmatch(r"[0-9a-f]{32}", attempt_id) is None
        ):
            raise GitCloneError("Invalid indexing attempt ID.")

        try:
            workspace_root = self.workspace.expanduser()
            workspace_root.mkdir(parents=True, exist_ok=True)
            workspace_root = workspace_root.resolve(strict=True)

            destination_parent = workspace_root / str(repository_id)

            if attempt_id is not None:
                destination_parent = (
                    destination_parent / "attempts" / attempt_id
                )

            destination_parent.mkdir(parents=True, exist_ok=True)
            destination_parent = destination_parent.resolve(strict=True)

            if not destination_parent.is_relative_to(workspace_root):
                raise GitCloneError(
                    "Indexing workspace resolves outside its configured directory."
                )

            destination = destination_parent / "source"

            if destination.exists() or destination.is_symlink():
                raise GitCloneError(
                    "Indexing attempt workspace already exists."
                )

            # Each clone operates in its own isolated staging directory.
            with tempfile.TemporaryDirectory(
                prefix=f"repomind-git-{repository_id}-",
                dir=self.workspace,
            ) as temporary_directory:
                staging_destination = (
                    Path(temporary_directory) / "source"
                )

                askpass = Path(temporary_directory) / "askpass.sh"

                askpass.write_text(
                    "#!/bin/sh\n"
                    'case "$1" in\n'
                    '  *Username*) printf "%s\\n" "x-access-token" ;;\n'
                    '  *) printf "%s\\n" "$GITHUB_TOKEN" ;;\n'
                    "esac\n",
                    encoding="utf-8",
                )
                askpass.chmod(0o700)

                environment = self._authenticated_git_environment(
                    askpass,
                    access_token,
                )

                allowed_environment = {
                    "http_proxy",
                    "https_proxy",
                    "all_proxy",
                    "no_proxy",
                    "ssl_cert_file",
                    "ssl_cert_dir",
                }

                for key, value in os.environ.items():
                    if key.lower() in allowed_environment:
                        environment[key] = value

                process = await asyncio.create_subprocess_exec(
                    "git",
                    "-c",
                    "credential.helper=",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    branch,
                    "--single-branch",
                    "--no-tags",
                    "--",
                    clone_url,
                    str(staging_destination),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=environment,
                    start_new_session=True,
                )

                try:
                    _, stderr = await asyncio.wait_for(
                        process.communicate(),
                        timeout=self.CLONE_TIMEOUT_SECONDS,
                    )
                except TimeoutError as exc:
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass

                    try:
                        await asyncio.wait_for(
                            process.communicate(),
                            timeout=5,
                        )
                    except TimeoutError:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass

                        await process.communicate()

                    raise GitCloneError(
                        "Repository cloning timed out."
                    ) from exc

                if process.returncode != 0:
                    error = stderr.decode(
                        "utf-8",
                        errors="replace",
                    ).strip()

                    error = error.replace(
                        access_token,
                        "[REDACTED]",
                    )

                    raise GitCloneError(
                        error[:1000] or "Git clone failed."
                    )

                if (
                    not staging_destination.is_dir()
                    or not (staging_destination / ".git").exists()
                ):
                    raise GitCloneError(
                        "Git clone completed without creating "
                        "a valid repository workspace."
                    )

                # Publish the clone atomically after successful validation.
                try:
                    os.rename(staging_destination, destination)
                except OSError as exc:
                    if destination.exists():
                        raise GitCloneError(
                            "Another indexing task created "
                            "the repository workspace."
                        ) from exc

                    raise GitCloneError(
                        "Unable to publish the cloned repository."
                    ) from exc

            return destination

        except GitCloneError:
            raise

        except OSError as exc:
            raise GitCloneError(
                "Unable to prepare the repository workspace."
            ) from exc
