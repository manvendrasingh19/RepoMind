import posixpath
from dataclasses import dataclass
from pathlib import PurePosixPath

from app.services.ast_parser_service import ParsedFile, ParsedImport


@dataclass(frozen=True)
class ResolvedImport:
    """An import linked to one or more repository source files."""

    module: str
    paths: tuple[str, ...]
    imported_names: tuple[str, ...]
    aliases: tuple[tuple[str, str], ...]
    line: int


class RepositoryImportResolver:
    """Resolve import declarations to files within a repository snapshot."""

    TYPESCRIPT_EXTENSIONS = (
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
    )

    def resolve_file_imports(
        self,
        parsed_file: ParsedFile,
        repository_paths: set[str],
    ) -> tuple[ResolvedImport, ...]:
        """Resolve only imports whose targets exist in the repository."""

        resolved_imports = []

        for imported in parsed_file.imports:
            paths = self._resolve_paths(
                parsed_file.path,
                parsed_file.language,
                imported,
                repository_paths,
            )

            if not paths:
                continue

            resolved_imports.append(
                ResolvedImport(
                    module=imported.module,
                    paths=paths,
                    imported_names=imported.imported_names,
                    aliases=imported.aliases,
                    line=imported.line,
                )
            )

        return tuple(resolved_imports)

    def _resolve_paths(
        self,
        source_path: str,
        language: str,
        imported: ParsedImport,
        repository_paths: set[str],
    ) -> tuple[str, ...]:
        if language == "python":
            return self._resolve_python_module(
                imported.module,
                repository_paths,
            )

        if language in {"javascript", "typescript"}:
            return self._resolve_javascript_module(
                source_path,
                imported.module,
                repository_paths,
            )

        if language == "java":
            return self._resolve_java_import(
                imported,
                repository_paths,
            )

        if language in {"c", "cpp"}:
            return self._resolve_header(
                source_path,
                imported.module,
                repository_paths,
            )

        return ()

    @staticmethod
    def _suffix_matches(
        candidates: tuple[str, ...],
        repository_paths: set[str],
    ) -> tuple[str, ...]:
        """Find exact or repository-root-independent path matches."""

        matches = set()

        for path in repository_paths:
            for candidate in candidates:
                if path == candidate or path.endswith(f"/{candidate}"):
                    matches.add(path)

        return tuple(sorted(matches))

    def _resolve_python_module(
        self,
        module: str,
        repository_paths: set[str],
    ) -> tuple[str, ...]:
        """Resolve absolute and relative Python module paths."""

        module = module.strip()

        if not module:
            return ()

        if module.startswith("."):
            level = len(module) - len(module.lstrip("."))
            remainder = module[level:].replace(".", "/")

            # One leading dot means the current package.
            package = PurePosixPath(remainder or ".")

            candidates = [str(package.with_suffix(".py"))]

            package_init = str(package / "__init__.py")
            if package_init not in candidates:
                candidates.append(package_init)

            return self._suffix_matches(
                tuple(candidates),
                repository_paths,
            )

        module_path = module.replace(".", "/")
        candidates = (
            f"{module_path}.py",
            f"{module_path}/__init__.py",
        )

        return self._suffix_matches(candidates, repository_paths)

    def _resolve_javascript_module(
        self,
        source_path: str,
        module: str,
        repository_paths: set[str],
    ) -> tuple[str, ...]:
        """Resolve relative JavaScript, TypeScript, and TSX modules."""

        if not module.startswith("."):
            # Bare package imports are treated as external dependencies.
            return ()

        parent = PurePosixPath(source_path).parent
        base = posixpath.normpath(str(parent / module))

        candidates = [base]

        if not PurePosixPath(base).suffix:
            candidates.extend(
                base + extension
                for extension in self.TYPESCRIPT_EXTENSIONS
            )

            candidates.extend(
                f"{base}/index{extension}"
                for extension in self.TYPESCRIPT_EXTENSIONS
            )

        return tuple(
            sorted(
                candidate
                for candidate in candidates
                if candidate in repository_paths
            )
        )

    def _resolve_java_import(
        self,
        imported: ParsedImport,
        repository_paths: set[str],
    ) -> tuple[str, ...]:
        """Resolve explicit Java type imports to their source files."""

        if not imported.module or not imported.imported_names:
            return ()

        candidates = []

        for imported_name in imported.imported_names:
            if imported_name == "*":
                continue

            qualified_name = f"{imported.module}.{imported_name}"
            candidates.append(
                qualified_name.replace(".", "/") + ".java"
            )

        return self._suffix_matches(
            tuple(candidates),
            repository_paths,
        )

    def _resolve_header(
        self,
        source_path: str,
        module: str,
        repository_paths: set[str],
    ) -> tuple[str, ...]:
        """Resolve C/C++ quoted and project-local header paths."""

        if not module:
            return ()

        normalized_module = posixpath.normpath(module)
        parent = PurePosixPath(source_path).parent
        relative_candidate = posixpath.normpath(
            str(parent / normalized_module)
        )

        candidates = {
            normalized_module,
            relative_candidate,
        }

        matches = {
            path
            for path in repository_paths
            if path in candidates
        }

        # A basename fallback is accepted only when it is unambiguous.
        if not matches:
            basename_matches = {
                path
                for path in repository_paths
                if PurePosixPath(path).name
                == PurePosixPath(module).name
            }

            if len(basename_matches) == 1:
                matches = basename_matches

        return tuple(sorted(matches))
