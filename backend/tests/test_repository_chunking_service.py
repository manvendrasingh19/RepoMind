import hashlib
from types import SimpleNamespace

import pytest
from bson import ObjectId

from app.models.indexed_file_version import (
    FileVersionParsingStatus,
    IndexedFileVersionModel,
)
from app.models.symbol import SymbolKind
from app.models.symbol_version import SymbolVersionModel
from app.services.repository_chunking_service import RepositoryChunkingService

pytestmark = pytest.mark.unit


def _make_case(
    tmp_path,
    source: bytes,
    parsing_status=FileVersionParsingStatus.COMPLETED,
):
    repository_id = ObjectId()
    scan_id = ObjectId()
    relative_path = "src/main.py"

    source_path = tmp_path / relative_path
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source)

    scanned_file = SimpleNamespace(
        path=relative_path,
        language="python",
        blob_sha="test-blob-sha",
        content_hash=hashlib.sha256(source).hexdigest(),
        size=len(source),
    )

    scan = SimpleNamespace(
        repository_id=repository_id,
        root=tmp_path,
        files=(scanned_file,),
    )

    file_version = IndexedFileVersionModel(
        repository_id=repository_id,
        scan_id=scan_id,
        path=relative_path,
        language="python",
        blob_sha="test-blob-sha",
        content_hash=scanned_file.content_hash,
        size=len(source),
        parsing_status=parsing_status,
    )

    registration = SimpleNamespace(
        files_by_path={relative_path: file_version},
        total_files=1,
    )

    return repository_id, scan_id, scan, registration, file_version


def _make_symbol(
    repository_id,
    scan_id,
    file_version_id,
    start_line,
    end_line,
    kind=SymbolKind.FUNCTION,
    **overrides,
):
    values = {
        "repository_id": repository_id,
        "scan_id": scan_id,
        "file_version_id": file_version_id,
        "name": "calculate",
        "qualified_name": "calculate",
        "kind": kind,
        "signature": "calculate(x)",
        "docstring": "Calculate a result.",
        "start_line": start_line,
        "end_line": end_line,
    }
    values.update(overrides)
    return SymbolVersionModel(**values)


def test_build_chunks_preserves_symbol_metadata_and_uncovered_source(tmp_path):
    source = (
        b"import os\n"
        b"\n"
        b"CONST = 3\n"
        b"\n"
        b"def calculate(x):\n"
        b"    return x + CONST\n"
        b"\n"
        b"# trailing comment\n"
    )

    repository_id, scan_id, scan, registration, file_version = _make_case(
        tmp_path,
        source,
    )

    symbol = _make_symbol(
        repository_id,
        scan_id,
        file_version.id,
        start_line=5,
        end_line=6,
    )

    chunks = RepositoryChunkingService().build_chunks(
        scan,
        registration,
        [symbol],
        scan_id,
    )

    symbol_chunks = [
        chunk for chunk in chunks
        if chunk.symbol_id == str(symbol.id)
    ]
    file_chunks = [
        chunk for chunk in chunks
        if chunk.symbol_id is None
    ]

    assert len(symbol_chunks) == 1

    symbol_chunk = symbol_chunks[0]
    assert symbol_chunk.content == (
        "def calculate(x):\n"
        "    return x + CONST"
    )
    assert symbol_chunk.file_path == "src/main.py"
    assert symbol_chunk.language == "python"
    assert symbol_chunk.file_version_id == str(file_version.id)
    assert symbol_chunk.start_line == 5
    assert symbol_chunk.end_line == 6
    assert symbol_chunk.symbol_kind == SymbolKind.FUNCTION.value
    assert symbol_chunk.qualified_name == "calculate"
    assert symbol_chunk.signature == "calculate(x)"
    assert symbol_chunk.docstring == "Calculate a result."

    assert len(file_chunks) == 2
    assert any(
        "import os" in chunk.content
        and "CONST = 3" in chunk.content
        and chunk.start_line == 1
        and chunk.end_line == 4
        for chunk in file_chunks
    )
    assert any(
        "# trailing comment" in chunk.content
        and chunk.start_line == 7
        and chunk.end_line == 8
        for chunk in file_chunks
    )


def test_module_symbols_are_not_emitted_as_symbol_chunks(tmp_path):
    source = b"x = 1\ny = 2\n"

    repository_id, scan_id, scan, registration, file_version = _make_case(
        tmp_path,
        source,
    )

    module_symbol = _make_symbol(
        repository_id,
        scan_id,
        file_version.id,
        start_line=1,
        end_line=2,
        kind=SymbolKind.MODULE,
        name="main",
        qualified_name="main",
    )

    chunks = RepositoryChunkingService().build_chunks(
        scan,
        registration,
        [module_symbol],
        scan_id,
    )

    assert len(chunks) == 1
    assert chunks[0].symbol_id is None
    assert chunks[0].content == "x = 1\ny = 2"


def test_files_with_non_completed_parsing_status_are_skipped(tmp_path):
    _, scan_id, scan, registration, _ = _make_case(
        tmp_path,
        b"def calculate():\n    return 42\n",
        parsing_status=FileVersionParsingStatus.FAILED,
    )

    chunks = RepositoryChunkingService().build_chunks(
        scan,
        registration,
        [],
        scan_id,
    )

    assert chunks == []


def test_registration_file_count_must_match_scan(tmp_path):
    _, scan_id, scan, registration, _ = _make_case(
        tmp_path,
        b"x = 1\n",
    )

    registration.total_files = 2

    with pytest.raises(ValueError, match="registration does not match"):
        RepositoryChunkingService().build_chunks(
            scan,
            registration,
            [],
            scan_id,
        )


@pytest.mark.parametrize("mismatch", ["repository_id", "scan_id"])
def test_symbols_from_another_repository_or_snapshot_are_rejected(
    tmp_path,
    mismatch,
):
    repository_id, scan_id, scan, registration, file_version = _make_case(
        tmp_path,
        b"def calculate():\n    return 42\n",
    )

    symbol = _make_symbol(
        repository_id,
        scan_id,
        file_version.id,
        start_line=1,
        end_line=2,
    )

    if mismatch == "repository_id":
        symbol = symbol.model_copy(
            update={"repository_id": ObjectId()}
        )
    else:
        symbol = symbol.model_copy(
            update={"scan_id": ObjectId()}
        )

    with pytest.raises(ValueError, match="another repository snapshot"):
        RepositoryChunkingService().build_chunks(
            scan,
            registration,
            [symbol],
            scan_id,
        )


def test_file_version_from_another_snapshot_is_rejected(tmp_path):
    _repository_id, scan_id, scan, registration, file_version = _make_case(
        tmp_path,
        b"x = 1\n",
    )

    registration.files_by_path["src/main.py"] = file_version.model_copy(
        update={"scan_id": ObjectId()}
    )

    with pytest.raises(ValueError, match="another snapshot"):
        RepositoryChunkingService().build_chunks(
            scan,
            registration,
            [],
            scan_id,
        )


def test_missing_file_version_registration_is_rejected(tmp_path):
    _, scan_id, scan, registration, _ = _make_case(
        tmp_path,
        b"x = 1\n",
    )

    registration.files_by_path = {}

    with pytest.raises(RuntimeError, match="Missing file version"):
        RepositoryChunkingService().build_chunks(
            scan,
            registration,
            [],
            scan_id,
        )


@pytest.mark.parametrize(
    ("start_line", "end_line"),
    [
        (3, 2),
        (1, 4),
    ],
)
def test_invalid_ast_source_ranges_are_rejected(
    tmp_path,
    start_line,
    end_line,
):
    repository_id, scan_id, scan, registration, file_version = _make_case(
        tmp_path,
        b"one\n two\nthree\n",
    )

    symbol = _make_symbol(
        repository_id,
        scan_id,
        file_version.id,
        start_line=start_line,
        end_line=end_line,
    )

    with pytest.raises(ValueError, match="Invalid AST source range"):
        RepositoryChunkingService().build_chunks(
            scan,
            registration,
            [symbol],
            scan_id,
        )


def test_split_lines_preserves_line_boundaries_and_locations():
    chunker = RepositoryChunkingService()
    chunker.MAX_CHUNK_CHARACTERS = 10

    chunks = chunker._split_lines(
        lines=["12345", "6789", "abcde"],
        start_line=20,
        file_path="src/example.py",
        language="python",
        file_version_id="version-1",
    )

    assert [chunk.content for chunk in chunks] == [
        "12345",
        "6789",
        "abcde",
    ]
    assert [
        (chunk.start_line, chunk.end_line)
        for chunk in chunks
    ] == [
        (20, 20),
        (21, 21),
        (22, 22),
    ]
    assert [chunk.chunk_index for chunk in chunks] == [0, 1, 2]
    assert all(len(chunk.content) <= 10 for chunk in chunks)


def test_exceptionally_long_line_is_split_without_losing_source_location():
    chunker = RepositoryChunkingService()
    chunker.MAX_CHUNK_CHARACTERS = 4

    chunks = chunker._split_lines(
        lines=["a", "abcdefghij", "z"],
        start_line=10,
        file_path="src/example.py",
        language="python",
        file_version_id="version-1",
    )

    assert [chunk.content for chunk in chunks] == [
        "a",
        "abcd",
        "efgh",
        "ij",
        "z",
    ]

    assert "".join(chunk.content for chunk in chunks[1:4]) == "abcdefghij"

    assert [
        (chunk.start_line, chunk.end_line)
        for chunk in chunks
    ] == [
        (10, 10),
        (11, 11),
        (11, 11),
        (11, 11),
        (12, 12),
    ]

    assert [chunk.chunk_index for chunk in chunks] == [0, 1, 2, 3, 4]
    assert all(len(chunk.content) <= 4 for chunk in chunks)


def test_source_modified_after_scan_is_rejected(tmp_path):
    _, scan_id, scan, registration, _ = _make_case(
        tmp_path,
        b"value = 1\n",
    )

    # Same byte length, but different content hash.
    (tmp_path / "src" / "main.py").write_bytes(b"value = 2\n")

    with pytest.raises(ValueError, match="Source content changed"):
        RepositoryChunkingService().build_chunks(
            scan,
            registration,
            [],
            scan_id,
        )


def test_empty_source_produces_no_chunks(tmp_path):
    _, scan_id, scan, registration, _ = _make_case(
        tmp_path,
        b"",
    )

    chunks = RepositoryChunkingService().build_chunks(
        scan,
        registration,
        [],
        scan_id,
    )

    assert chunks == []
