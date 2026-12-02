
import asyncio
import os
import shutil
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

    async def clone_repository(
        self,
        repository_id: ObjectId,
        repository_url: str,
        access_token: str,
    ) -> Path:
        """Shallow-clone a GitHub repository using temporary credentials."""

        if not access_token:
            raise GitCloneError("GitHub access token is missing.")

        clone_url = self._validate_github_url(repository_url)

        destination = self.workspace / str(repository_id) / "source"

        if destination.exists():
            raise GitCloneError(
                "Repository workspace already exists."
            )

        try:
            destination.parent.mkdir(parents=True, exist_ok=True)

            with tempfile.TemporaryDirectory(
                prefix="repomind-git-"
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

                environment = os.environ.copy()
                environment.update(
                    {
                        "GIT_ASKPASS": str(askpass),
                        "GIT_ASKPASS_REQUIRE": "force",
                        "GIT_TERMINAL_PROMPT": "0",
                        "GITHUB_TOKEN": access_token,
                    }
                )

                process = await asyncio.create_subprocess_exec(
                    "git",
                    "-c",
                    "credential.helper=",
                    "clone",
                    "--depth",
                    "1",
                    "--single-branch",
                    "--no-tags",
                    "--",
                    clone_url,
                    str(destination),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=environment,
                )

                try:
                    _, stderr = await asyncio.wait_for(
                        process.communicate(),
                        timeout=self.CLONE_TIMEOUT_SECONDS,
                    )
                except TimeoutError as exc:
                    process.kill()
                    await process.communicate()
                    raise GitCloneError(
                        "Repository cloning timed out."
                    ) from exc

                if process.returncode != 0:
                    error = stderr.decode(
                        "utf-8",
                        errors="replace",
                    ).strip()

                    error = error.replace(access_token, "[REDACTED]")

                    raise GitCloneError(
                        error[:1000] or "Git clone failed."
                    )

            if not destination.is_dir():
                raise GitCloneError(
                    "Git clone completed without creating the workspace."
                )

            return destination

        except GitCloneError:
            shutil.rmtree(destination, ignore_errors=True)
            raise

        except OSError as exc:
            shutil.rmtree(destination, ignore_errors=True)
            raise GitCloneError(
                "Unable to create the repository workspace."
            ) from exc
