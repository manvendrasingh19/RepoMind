import hashlib
import stat
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import settings
from app.models.indexed_file_version import (
    FileVersionParsingStatus,
    IndexedFileVersionModel,
)
from app.models.symbol import SymbolKind
from app.models.symbol_version import SymbolVersionModel
from app.repositories.dependency_version_repository import (
    DependencyVersionRepository,
)
from app.repositories.indexed_file_version_repository import (
    IndexedFileVersionRepository,
)
from app.repositories.indexing_snapshot_repository import (
    IndexingSnapshotRepository,
)
from app.repositories.repository_repository import RepositoryRepository
from app.repositories.symbol_version_repository import SymbolVersionRepository
from app.services.ast_parser_service import ASTParserError, ParsedFile
from app.services.repository_ast_extraction_service import (
    RepositoryASTExtractionService,
)
from app.services.repository_dependency_resolver import (
    ImportDependencyResolutionResult,
    SymbolDependencyResolutionResult,
)
from app.services.repository_scanner_service import RepositoryScanResult


@dataclass(frozen=True)
class SnapshotFileRegistrationResult:
    """File-version records registered for one repository snapshot."""

    files_by_path: dict[str, IndexedFileVersionModel]
    total_files: int
    supported_files: int
    skipped_files: int
    persistence_stats: dict[str, int]


@dataclass(frozen=True)
class SymbolExtractionResult:
    """Symbol extraction and persistence statistics for one snapshot."""

    total_files: int
    completed_files: int
    failed_files: int
    skipped_files: int
    extracted_symbols: int
    syntax_error_files: tuple[str, ...]
    errors: tuple[str, ...]
    parsed_files: tuple[ParsedFile, ...]

@dataclass(frozen=True)
class DependencyPersistenceResult:
    """Dependency persistence statistics for one snapshot."""

    module_import_edges: int
    symbol_edges: int
    total_edges: int
    persistence_stats: dict[str, int]

@dataclass(frozen=True)
class SnapshotFinalizationResult:
    """Validation and activation result for a completed snapshot."""

    indexed_file_count: int
    symbol_count: int
    dependency_count: int
    activated: bool

class RepositoryIndexingService:
    """Orchestrate repository indexing and snapshot persistence."""

    RETRIEVAL_BATCH_SIZE = 500
    PARSE_BATCH_SIZE = 50

    def __init__(self, database: AsyncDatabase):
        self.file_versions = IndexedFileVersionRepository(database)
        self.symbol_versions = SymbolVersionRepository(database)
        self.ast_extraction = RepositoryASTExtractionService()
        self.dependency_versions = DependencyVersionRepository(database)
        self.snapshots = IndexingSnapshotRepository(database)
        self.repositories = RepositoryRepository(database)

    async def register_snapshot_files(
        self,
        scan: RepositoryScanResult,
        scan_id: ObjectId,
        user_id: ObjectId,
    ) -> SnapshotFileRegistrationResult:
        """Register every eligible file before AST extraction."""

        indexed_files = [
            IndexedFileVersionModel(
                repository_id=scan.repository_id,
                scan_id=scan_id,
                path=file.path,
                language=file.language,
                blob_sha=file.blob_sha,
                content_hash=file.content_hash,
                size=file.size,
                parsing_status=FileVersionParsingStatus.PENDING,
            )
            for file in scan.files
        ]

        persistence_stats = await self.file_versions.upsert_many(
            repository_id=scan.repository_id,
            scan_id=scan_id,
            indexed_files=indexed_files,
            user_id=user_id,
        )

        files_by_path: dict[str, IndexedFileVersionModel] = {}

        for offset in range(
            0,
            len(indexed_files),
            self.RETRIEVAL_BATCH_SIZE,
        ):
            batch = await self.file_versions.list_by_snapshot(
                repository_id=scan.repository_id,
                scan_id=scan_id,
                user_id=user_id,
                skip=offset,
                limit=self.RETRIEVAL_BATCH_SIZE,
            )

            for file_version in batch:
                if file_version.path in files_by_path:
                    raise RuntimeError(
                        f"Duplicate file version path: {file_version.path}"
                    )

                files_by_path[file_version.path] = file_version

        if len(files_by_path) != len(indexed_files):
            raise RuntimeError(
                "File-version registration is incomplete: "
                f"expected {len(indexed_files)}, "
                f"retrieved {len(files_by_path)}."
            )

        supported_languages = set(self.ast_extraction.extractors)

        supported_files = 0
        skipped_files = 0

        for file_version in files_by_path.values():
            if file_version.language in supported_languages:
                supported_files += 1
                continue

            updated = await self.file_versions.update_parsing_status(
                repository_id=scan.repository_id,
                scan_id=scan_id,
                file_version_id=file_version.id,
                user_id=user_id,
                status=FileVersionParsingStatus.SKIPPED,
            )

            if not updated:
                raise RuntimeError(
                    f"Unable to mark unsupported file as skipped: "
                    f"{file_version.path}"
                )

            files_by_path[file_version.path] = file_version.model_copy(
                update={
                    "parsing_status": FileVersionParsingStatus.SKIPPED.value,
                }
            )

            skipped_files += 1

        return SnapshotFileRegistrationResult(
            files_by_path=files_by_path,
            total_files=len(files_by_path),
            supported_files=supported_files,
            skipped_files=skipped_files,
            persistence_stats=persistence_stats,
        )

    @staticmethod
    def _read_scanned_source(
        scan: RepositoryScanResult,
        file_path: str,
        expected_content_hash: str,
        expected_size: int,
    ) -> bytes:
        """Safely read and verify a file from the scanned workspace."""

        relative_path = PurePosixPath(file_path)

        if (
            relative_path.is_absolute()
            or ".." in relative_path.parts
            or not relative_path.parts
        ):
            raise ValueError("Invalid repository-relative file path.")

        repository_root = scan.root.resolve(strict=True)
        candidate = repository_root.joinpath(*relative_path.parts)

        file_info = candidate.lstat()

        if not stat.S_ISREG(file_info.st_mode):
            raise ValueError("Scanned source is not a regular file.")

        resolved_path = candidate.resolve(strict=True)

        if not resolved_path.is_relative_to(repository_root):
            raise ValueError("Scanned source escapes the repository root.")

        max_file_size = settings.repository_max_file_size_bytes

        if file_info.st_size > max_file_size:
            raise ValueError("Source file exceeds the configured size limit.")

        with candidate.open("rb") as source_file:
            source = source_file.read(max_file_size + 1)

        if len(source) > max_file_size:
            raise ValueError("Source file grew beyond the configured limit.")

        if len(source) != expected_size:
            raise ValueError("Source size changed after repository scanning.")

        actual_hash = hashlib.sha256(source).hexdigest()

        if actual_hash != expected_content_hash:
            raise ValueError("Source content changed after repository scanning.")

        return source

    async def create_module_symbols(
        self,
        scan: RepositoryScanResult,
        registration: SnapshotFileRegistrationResult,
        extraction: SymbolExtractionResult,
        scan_id: ObjectId,
        user_id: ObjectId,
    ) -> dict[str, SymbolVersionModel]:
        """Create one stable module symbol for every parsed source file."""

        if extraction.total_files != registration.total_files:
            raise ValueError(
                "Extraction and file-registration counts do not match."
            )

        module_symbols: dict[str, SymbolVersionModel] = {}

        for parsed_file in extraction.parsed_files:
            if parsed_file.path in module_symbols:
                raise ValueError(
                    f"Duplicate parsed file: {parsed_file.path}"
                )

            file_version = registration.files_by_path.get(
                parsed_file.path
            )

            if file_version is None:
                raise RuntimeError(
                    f"Missing file version for module: {parsed_file.path}"
                )

            if (
                file_version.repository_id != scan.repository_id
                or file_version.scan_id != scan_id
            ):
                raise ValueError(
                    "Module file version belongs to another snapshot."
                )

            # Generate a stable ObjectId for retry-safe module persistence.
            identity = (
                b"repomind-module-symbol-v1:"
                + scan.repository_id.binary
                + scan_id.binary
                + file_version.id.binary
            )
            module_id = ObjectId(hashlib.sha256(identity).digest()[:12])

            module_name = PurePosixPath(parsed_file.path).name

            module_symbols[parsed_file.path] = SymbolVersionModel(
                id=module_id,
                repository_id=scan.repository_id,
                scan_id=scan_id,
                file_version_id=file_version.id,
                name=module_name,
                qualified_name=f"module:{parsed_file.path}",
                kind=SymbolKind.MODULE,
                signature=f"module {parsed_file.path}",
                docstring=None,
                start_line=1,
                end_line=1,
            )

        if module_symbols:
            await self.symbol_versions.create_many(
                repository_id=scan.repository_id,
                scan_id=scan_id,
                symbols=list(module_symbols.values()),
                user_id=user_id,
            )

        return module_symbols

    async def parse_and_persist_symbols(
        self,
        scan: RepositoryScanResult,
        registration: SnapshotFileRegistrationResult,
        scan_id: ObjectId,
        user_id: ObjectId,
    ) -> SymbolExtractionResult:
        """Parse registered source files and persist versioned symbols."""

        if registration.total_files != len(scan.files):
            raise ValueError(
                "Registered file count does not match the scan result."
            )

        completed_files = 0
        failed_files = 0
        skipped_files = 0
        extracted_symbols = 0

        syntax_error_files: list[str] = []
        errors: list[str] = []
        parsed_files: list[ParsedFile] = []

        for offset in range(
            0,
            len(scan.files),
            self.PARSE_BATCH_SIZE,
        ):
            file_batch = scan.files[
                offset:offset + self.PARSE_BATCH_SIZE
            ]

            batch_symbols: list[SymbolVersionModel] = []
            pending_status_updates = []
            already_completed = 0
            already_skipped = 0

            for scanned_file in file_batch:
                file_version = registration.files_by_path.get(
                    scanned_file.path
                )

                if file_version is None:
                    raise RuntimeError(
                        f"Missing registered file version: {scanned_file.path}"
                    )

                current_status = FileVersionParsingStatus(
                    file_version.parsing_status
                )

                if (
                    file_version.repository_id != scan.repository_id
                    or file_version.scan_id != scan_id
                ):
                    raise ValueError(
                        "Registered file belongs to another snapshot."
                    )

                if current_status == FileVersionParsingStatus.COMPLETED:
                    already_completed += 1
                    continue

                if current_status == FileVersionParsingStatus.SKIPPED:
                    already_skipped += 1
                    continue

                if current_status in {
                    FileVersionParsingStatus.PENDING,
                    FileVersionParsingStatus.FAILED,
                }:
                    claimed = await self.file_versions.update_parsing_status(
                        repository_id=scan.repository_id,
                        scan_id=scan_id,
                        file_version_id=file_version.id,
                        user_id=user_id,
                        status=FileVersionParsingStatus.PARSING,
                    )

                    if not claimed:
                        raise RuntimeError(
                            f"Unable to claim file for parsing: "
                            f"{scanned_file.path}"
                        )

                elif current_status != FileVersionParsingStatus.PARSING:
                    raise RuntimeError(
                        f"Unexpected parsing status for "
                        f"{scanned_file.path}: {current_status.value}"
                    )

                final_status = FileVersionParsingStatus.COMPLETED

                try:
                    source = self._read_scanned_source(
                        scan,
                        scanned_file.path,
                        scanned_file.content_hash,
                        scanned_file.size,
                    )

                    if scanned_file.language is None:
                        raise ValueError(
                            "Supported source file has no language."
                        )

                    parsed_file = self.ast_extraction.extract_file(
                        source=source,
                        language=scanned_file.language,
                        file_path=scanned_file.path,
                    )
                    parsed_files.append(parsed_file)

                    for symbol in parsed_file.symbols:
                        batch_symbols.append(
                            SymbolVersionModel(
                                repository_id=scan.repository_id,
                                scan_id=scan_id,
                                file_version_id=file_version.id,
                                name=symbol.name,
                                qualified_name=symbol.qualified_name,
                                kind=symbol.kind,
                                signature=symbol.signature,
                                docstring=symbol.docstring,
                                start_line=symbol.start_line,
                                end_line=symbol.end_line,
                            )
                        )

                    if parsed_file.has_syntax_errors:
                        final_status = FileVersionParsingStatus.FAILED
                        syntax_error_files.append(scanned_file.path)
                        errors.append(
                            f"{scanned_file.path}: Tree-sitter reported "
                            "syntax errors; partial symbols were retained."
                        )

                except (ASTParserError, OSError, ValueError) as exc:
                    final_status = FileVersionParsingStatus.FAILED
                    errors.append(
                        f"{scanned_file.path}: "
                        f"{type(exc).__name__}: {str(exc)[:300]}"
                    )

                pending_status_updates.append(
                    (file_version, final_status)
                )

            if batch_symbols:
                try:
                    await self.symbol_versions.create_many(
                        repository_id=scan.repository_id,
                        scan_id=scan_id,
                        symbols=batch_symbols,
                        user_id=user_id,
                    )
                except Exception as exc:
                    for file_version, _ in pending_status_updates:
                        await self.file_versions.update_parsing_status(
                            repository_id=scan.repository_id,
                            scan_id=scan_id,
                            file_version_id=file_version.id,
                            user_id=user_id,
                            status=FileVersionParsingStatus.FAILED,
                        )

                    raise RuntimeError(
                        "Symbol persistence failed for a file batch."
                    ) from exc

                extracted_symbols += len(batch_symbols)

            for file_version, final_status in pending_status_updates:
                updated = await self.file_versions.update_parsing_status(
                    repository_id=scan.repository_id,
                    scan_id=scan_id,
                    file_version_id=file_version.id,
                    user_id=user_id,
                    status=final_status,
                )

                if not updated:
                    raise RuntimeError(
                        f"Unable to finalize parsing status for "
                        f"{file_version.path}."
                    )

                # Keep the in-memory registration synchronized with MongoDB.
                # Downstream stages, including semantic chunking, reuse these
                # file-version models after parsing has completed.
                registration.files_by_path[file_version.path] = (
                    file_version.model_copy(
                        update={"parsing_status": final_status.value}
                    )
                )

                if final_status == FileVersionParsingStatus.COMPLETED:
                    completed_files += 1
                else:
                    failed_files += 1

            completed_files += already_completed
            skipped_files += already_skipped

        return SymbolExtractionResult(
            total_files=len(scan.files),
            completed_files=completed_files,
            failed_files=failed_files,
            skipped_files=skipped_files,
            extracted_symbols=extracted_symbols,
            syntax_error_files=tuple(syntax_error_files),
            errors=tuple(errors),
            parsed_files=tuple(parsed_files),
        )

    async def persist_dependencies(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        user_id: ObjectId,
        module_result: ImportDependencyResolutionResult,
        symbol_result: SymbolDependencyResolutionResult,
    ) -> DependencyPersistenceResult:
        """Persist module and symbol dependency edges for one snapshot."""

        module_dependencies = list(module_result.dependencies)
        symbol_dependencies = list(symbol_result.dependencies)

        dependencies = module_dependencies + symbol_dependencies

        seen_edges = set()

        for dependency in dependencies:
            if (
                dependency.repository_id != repository_id
                or dependency.scan_id != scan_id
            ):
                raise ValueError(
                    "Dependency belongs to another repository snapshot."
                )

            edge_key = (
                dependency.source_symbol_version_id,
                dependency.target_symbol_version_id,
                str(dependency.relation),
            )

            if edge_key in seen_edges:
                raise ValueError(
                    "Duplicate dependency identities found across "
                    "resolution stages."
                )

            seen_edges.add(edge_key)

        persistence_stats = await self.dependency_versions.create_many(
            repository_id=repository_id,
            scan_id=scan_id,
            dependencies=dependencies,
            user_id=user_id,
        )

        if persistence_stats["submitted"] != len(dependencies):
            raise RuntimeError(
                "Dependency persistence submission count mismatch."
            )

        return DependencyPersistenceResult(
            module_import_edges=len(module_dependencies),
            symbol_edges=len(symbol_dependencies),
            total_edges=len(dependencies),
            persistence_stats=persistence_stats,
        )

    async def finalize_snapshot(
        self,
        scan: RepositoryScanResult,
        registration: SnapshotFileRegistrationResult,
        extraction: SymbolExtractionResult,
        module_symbols: dict[str, SymbolVersionModel],
        dependency_result: DependencyPersistenceResult,
        scan_id: ObjectId,
        user_id: ObjectId,
        job_id: ObjectId,
        lock_id: str,
        lease_seconds: int = 300,
    ) -> SnapshotFinalizationResult:
        """Validate, finalize, and atomically activate a repository snapshot."""

        repository_id = scan.repository_id

        async def renew_lease() -> None:
            renewed = await self.repositories.renew_indexing_lock(
                repository_id=repository_id,
                user_id=user_id,
                job_id=job_id,
                lock_id=lock_id,
                lease_seconds=lease_seconds,
            )

            if not renewed:
                raise RuntimeError(
                    "Indexing lease was lost during snapshot finalization."
                )

        # 1. Verify snapshot ownership and lifecycle state.
        snapshot = await self.snapshots.get_by_id(scan_id, user_id)

        if snapshot is None:
            raise PermissionError(
                "Snapshot does not exist or access is denied."
            )

        if (
            snapshot.repository_id != repository_id
            or snapshot.status != "building"
            or snapshot.job_id != job_id
            or snapshot.attempt_id != lock_id
        ):
            raise ValueError(
                "Snapshot does not belong to this repository "
                "and indexing attempt, or is not in the building state."
            )

        await renew_lease()

        # 2. Validate the scanner, registration, and extraction results.
        scan_paths = {file.path for file in scan.files}

        if len(scan_paths) != len(scan.files):
            raise ValueError("Scanner returned duplicate file paths.")

        if (
            registration.total_files != len(scan.files)
            or set(registration.files_by_path) != scan_paths
        ):
            raise ValueError(
                "File registration does not match the repository scan."
            )

        if (
            registration.supported_files + registration.skipped_files
            != registration.total_files
        ):
            raise ValueError(
                "File registration statistics are inconsistent."
            )

        extraction_total = (
            extraction.completed_files
            + extraction.failed_files
            + extraction.skipped_files
        )

        if (
            extraction.total_files != registration.total_files
            or extraction_total != extraction.total_files
        ):
            raise ValueError(
                "File extraction statistics are inconsistent."
            )

        if (
            extraction.failed_files > 0
            or extraction.errors
            or extraction.syntax_error_files
        ):
            raise RuntimeError(
                "Cannot finalize a snapshot with extraction failures."
            )

        if (
            extraction.completed_files != registration.supported_files
            or extraction.skipped_files != registration.skipped_files
        ):
            raise ValueError(
                "Registration and extraction results do not match."
            )

        parsed_paths = {
            parsed_file.path for parsed_file in extraction.parsed_files
        }

        if (
            len(parsed_paths) != len(extraction.parsed_files)
            or parsed_paths != set(module_symbols)
            or len(module_symbols) != extraction.completed_files
        ):
            raise ValueError(
                "Parsed files and module symbols do not match."
            )

        # Verify each module belongs to its registered file version.
        for path, module_symbol in module_symbols.items():
            file_version = registration.files_by_path[path]

            if (
                module_symbol.repository_id != repository_id
                or module_symbol.scan_id != scan_id
                or module_symbol.file_version_id != file_version.id
                or module_symbol.kind != SymbolKind.MODULE
            ):
                raise ValueError(
                    f"Invalid module symbol association for {path}."
                )

        # 3. Validate dependency persistence statistics.
        expected_dependency_count = (
            dependency_result.module_import_edges
            + dependency_result.symbol_edges
        )

        if (
            dependency_result.total_edges != expected_dependency_count
            or dependency_result.persistence_stats.get("submitted")
            != expected_dependency_count
        ):
            raise ValueError(
                "Dependency persistence statistics are inconsistent."
            )

        # 4. Verify actual file records and their terminal statuses.
        persisted_files = []
        skip = 0

        while True:
            batch = await self.file_versions.list_by_snapshot(
                repository_id=repository_id,
                scan_id=scan_id,
                user_id=user_id,
                skip=skip,
                limit=self.RETRIEVAL_BATCH_SIZE,
            )

            persisted_files.extend(batch)

            if len(batch) < self.RETRIEVAL_BATCH_SIZE:
                break

            skip += len(batch)
            await renew_lease()

        if len(persisted_files) != registration.total_files:
            raise RuntimeError(
                "Persisted file count does not match registered files."
            )

        persisted_files_by_path = {
            file_version.path: file_version
            for file_version in persisted_files
        }

        if (
            len(persisted_files_by_path) != len(persisted_files)
            or set(persisted_files_by_path) != scan_paths
        ):
            raise RuntimeError(
                "Persisted file paths do not match the scanned repository."
            )

        for path, registered_file in registration.files_by_path.items():
            persisted_file = persisted_files_by_path[path]

            if persisted_file.id != registered_file.id:
                raise RuntimeError(
                    f"File version identity mismatch for {path}."
                )

        status_counts = Counter(
            (
                file_version.parsing_status.value
                if hasattr(file_version.parsing_status, "value")
                else str(file_version.parsing_status)
            )
            for file_version in persisted_files
        )

        terminal_statuses = {
            FileVersionParsingStatus.COMPLETED.value,
            FileVersionParsingStatus.SKIPPED.value,
        }

        if set(status_counts) - terminal_statuses:
            raise RuntimeError(
                "Some files have non-terminal parsing statuses: "
                f"{dict(status_counts)}"
            )

        if (
            status_counts[FileVersionParsingStatus.COMPLETED.value]
            != extraction.completed_files
            or status_counts[FileVersionParsingStatus.SKIPPED.value]
            != extraction.skipped_files
        ):
            raise RuntimeError(
                "Persisted parsing statuses do not match extraction results."
            )

        # 5. Verify persisted symbols, including stable module symbols.
        persisted_symbols = []
        skip = 0

        while True:
            batch = await self.symbol_versions.list_by_snapshot(
                repository_id=repository_id,
                scan_id=scan_id,
                user_id=user_id,
                skip=skip,
                limit=self.RETRIEVAL_BATCH_SIZE,
            )

            persisted_symbols.extend(batch)

            if len(batch) < self.RETRIEVAL_BATCH_SIZE:
                break

            skip += len(batch)
            await renew_lease()

        persisted_symbol_ids = {
            symbol.id for symbol in persisted_symbols
        }

        expected_module_ids = {
            symbol.id for symbol in module_symbols.values()
        }

        if not expected_module_ids.issubset(persisted_symbol_ids):
            raise RuntimeError(
                "One or more module symbols were not persisted."
            )

        persisted_module_count = sum(
            1
            for symbol in persisted_symbols
            if symbol.kind == SymbolKind.MODULE
        )

        persisted_code_symbol_count = (
            len(persisted_symbols) - persisted_module_count
        )

        if (
            persisted_module_count != len(module_symbols)
            or persisted_code_symbol_count != extraction.extracted_symbols
        ):
            raise RuntimeError(
                "Persisted symbol counts do not match extraction results."
            )

        # 6. Verify persisted dependency records.
        persisted_dependency_count = (
            await self.dependency_versions.collection.count_documents(
                {
                    "repository_id": repository_id,
                    "scan_id": scan_id,
                }
            )
        )

        if persisted_dependency_count != expected_dependency_count:
            raise RuntimeError(
                "Persisted dependency count does not match resolution results."
            )

        # 7. Update statistics only after every validation succeeds.
        await renew_lease()

        updated_snapshot = await self.snapshots.update_statistics(
            snapshot_id=scan_id,
            user_id=user_id,
            discovered_file_count=scan.discovered_file_count,
            eligible_file_count=len(scan.files),
            indexed_file_count=extraction.completed_files,
            excluded_file_count=scan.excluded_file_count,
            oversized_file_count=scan.oversized_file_count,
            binary_file_count=scan.binary_file_count,
        )

        if updated_snapshot is None:
            raise RuntimeError(
                "Unable to update snapshot statistics."
            )

        # 8. Mark the validated snapshot READY.
        ready_snapshot = await self.snapshots.mark_ready(
            snapshot_id=scan_id,
            user_id=user_id,
        )

        if ready_snapshot is None:
            raise RuntimeError(
                "Unable to mark the snapshot as ready."
            )

        # 9. Atomically activate the READY snapshot.
        # This operation also releases the indexing lease.
        activated = await self.repositories.activate_snapshot(
            repository_id=repository_id,
            user_id=user_id,
            scan_id=scan_id,
            job_id=job_id,
            lock_id=lock_id,
        )

        return SnapshotFinalizationResult(
            indexed_file_count=extraction.completed_files,
            symbol_count=len(persisted_symbols),
            dependency_count=persisted_dependency_count,
            activated=activated,
        )