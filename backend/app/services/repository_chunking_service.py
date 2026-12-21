from collections import defaultdict

from bson import ObjectId

from app.models.indexed_file_version import FileVersionParsingStatus
from app.models.symbol import SymbolKind
from app.models.symbol_version import SymbolVersionModel
from app.services.repository_indexing_service import (
    RepositoryIndexingService,
    SnapshotFileRegistrationResult,
)
from app.services.repository_scanner_service import RepositoryScanResult
from app.services.vector_store_service import CodeChunk


class RepositoryChunkingService:
    """Build bounded, source-verified semantic chunks from AST symbols."""

    MAX_CHUNK_CHARACTERS = 6000

    def build_chunks(
        self,
        scan: RepositoryScanResult,
        registration: SnapshotFileRegistrationResult,
        symbols: list[SymbolVersionModel],
        scan_id: ObjectId,
    ) -> list[CodeChunk]:
        """Build symbol chunks and file-level chunks for one snapshot."""

        if registration.total_files != len(scan.files):
            raise ValueError("File registration does not match repository scan.")

        if any(
            symbol.repository_id != scan.repository_id
            or symbol.scan_id != scan_id
            for symbol in symbols
        ):
            raise ValueError("Symbol belongs to another repository snapshot.")

        symbols_by_file = defaultdict(list)

        for symbol in symbols:
            kind = SymbolKind(symbol.kind)

            if kind == SymbolKind.MODULE:
                continue

            symbols_by_file[symbol.file_version_id].append(symbol)

        chunks: list[CodeChunk] = []

        for scanned_file in scan.files:
            file_version = registration.files_by_path.get(scanned_file.path)

            if file_version is None:
                raise RuntimeError(
                    f"Missing file version: {scanned_file.path}"
                )

            if (
                file_version.repository_id != scan.repository_id
                or file_version.scan_id != scan_id
            ):
                raise ValueError("File version belongs to another snapshot.")

            if (
                FileVersionParsingStatus(file_version.parsing_status)
                != FileVersionParsingStatus.COMPLETED
            ):
                continue

            raw_source = RepositoryIndexingService._read_scanned_source(
                scan,
                scanned_file.path,
                scanned_file.content_hash,
                scanned_file.size,
            )

            source = raw_source.decode("utf-8-sig", errors="replace")
            lines = source.splitlines()

            if not lines:
                continue

            file_symbols = symbols_by_file.get(file_version.id, [])

            covered = [False] * len(lines)

            file_symbols.sort(
                key=lambda symbol: (
                    symbol.start_line,
                    symbol.end_line,
                    symbol.qualified_name,
                )
            )

            for symbol in file_symbols:
                if (
                    symbol.start_line < 1
                    or symbol.end_line < symbol.start_line
                    or symbol.end_line > len(lines)
                ):
                    raise ValueError(
                        f"Invalid AST source range for "
                        f"{symbol.qualified_name} in {scanned_file.path}."
                    )

                start_index = symbol.start_line - 1
                end_index = symbol.end_line

                for index in range(start_index, end_index):
                    covered[index] = True

                symbol_lines = lines[start_index:end_index]

                symbol_chunks = self._split_lines(
                    symbol_lines,
                    symbol.start_line,
                    file_path=scanned_file.path,
                    language=scanned_file.language,
                    file_version_id=str(file_version.id),
                    symbol_id=str(symbol.id),
                    symbol_kind=SymbolKind(symbol.kind).value,
                    qualified_name=symbol.qualified_name,
                    signature=symbol.signature,
                    docstring=symbol.docstring,
                )

                chunks.extend(symbol_chunks)

            # Capture imports, module-level statements, and other code
            # outside extracted symbol ranges.
            file_chunk_index = 0
            uncovered_lines = []
            uncovered_start = None

            for index, line in enumerate(lines):
                if not covered[index]:
                    if uncovered_start is None:
                        uncovered_start = index + 1
                    uncovered_lines.append(line)
                else:
                    if uncovered_lines:
                        chunks_for_segment = self._split_lines(
                            uncovered_lines,
                            uncovered_start,
                            file_path=scanned_file.path,
                            language=scanned_file.language,
                            file_version_id=str(file_version.id),
                            chunk_index_start=file_chunk_index,
                        )
                        chunks.extend(chunks_for_segment)
                        file_chunk_index += len(chunks_for_segment)

                    uncovered_lines = []
                    uncovered_start = None

            if uncovered_lines:
                chunks_for_segment = self._split_lines(
                    uncovered_lines,
                    uncovered_start,
                    file_path=scanned_file.path,
                    language=scanned_file.language,
                    file_version_id=str(file_version.id),
                    chunk_index_start=file_chunk_index,
                )
                chunks.extend(chunks_for_segment)

        return chunks

    def _split_lines(
        self,
        lines: list[str],
        start_line: int,
        file_path: str,
        language: str | None,
        file_version_id: str,
        symbol_id: str | None = None,
        symbol_kind: str | None = None,
        qualified_name: str | None = None,
        signature: str | None = None,
        docstring: str | None = None,
        chunk_index_start: int = 0,
    ) -> list[CodeChunk]:
        """Split source on line boundaries, preserving original locations."""

        chunks = []
        current_lines: list[str] = []
        current_start = start_line
        current_size = 0
        chunk_index = chunk_index_start

        def emit(content: str, first_line: int, last_line: int) -> None:
            nonlocal chunk_index

            if not content.strip():
                return

            chunks.append(
                CodeChunk(
                    content=content,
                    file_path=file_path,
                    language=language,
                    file_version_id=file_version_id,
                    start_line=first_line,
                    end_line=last_line,
                    chunk_index=chunk_index,
                    symbol_id=symbol_id,
                    symbol_kind=symbol_kind,
                    qualified_name=qualified_name,
                    signature=signature,
                    docstring=docstring,
                )
            )

            chunk_index += 1

        for offset, line in enumerate(lines):
            line_number = start_line + offset

            # Split exceptionally long individual lines without
            # losing their original source line number.
            if len(line) > self.MAX_CHUNK_CHARACTERS:
                if current_lines:
                    emit(
                        "\n".join(current_lines),
                        current_start,
                        line_number - 1,
                    )
                    current_lines = []
                    current_size = 0

                for position in range(
                    0,
                    len(line),
                    self.MAX_CHUNK_CHARACTERS,
                ):
                    emit(
                        line[position:position + self.MAX_CHUNK_CHARACTERS],
                        line_number,
                        line_number,
                    )
                continue

            if (
                current_lines
                and current_size + len(line) + 1 > self.MAX_CHUNK_CHARACTERS
            ):
                emit(
                    "\n".join(current_lines),
                    current_start,
                    line_number - 1,
                )
                current_lines = []
                current_size = 0

            if not current_lines:
                current_start = line_number

            current_lines.append(line)
            current_size += len(line) + 1

        if current_lines:
            emit(
                "\n".join(current_lines),
                current_start,
                start_line + len(lines) - 1,
            )

        return chunks
