import pytest

from app.core.config import settings
from app.models.dependency import DependencyType
from app.models.symbol import SymbolKind
from app.services.ast_parser_service import (
    ASTParserError,
    ASTParserService,
    UnsupportedLanguageError,
)
from app.services.repository_ast_extraction_service import (
    RepositoryASTExtractionService,
)

pytestmark = pytest.mark.unit


LANGUAGE_CASES = [
    (
        "python",
        "demo.py",
        "def greet():\n    return 'hello'\n",
    ),
    (
        "javascript",
        "demo.js",
        "function greet() { return 'hello'; }\n",
    ),
    (
        "typescript",
        "demo.ts",
        "function greet(): string { return 'hello'; }\n",
    ),
    (
        "java",
        "Demo.java",
        "class Demo { void greet() { } }\n",
    ),
    (
        "c",
        "demo.c",
        "void greet(void) { }\n",
    ),
    (
        "cpp",
        "demo.cpp",
        "void greet() { }\n",
    ),
]


@pytest.mark.parametrize(
    ("language", "file_path", "source"),
    LANGUAGE_CASES,
)
def test_parser_accepts_each_configured_language(
    language,
    file_path,
    source,
):
    parsed = ASTParserService().parse_tree(
        source=source.encode("utf-8"),
        language=language,
        file_path=file_path,
    )

    assert parsed.language == language
    assert parsed.file_path == file_path
    assert parsed.source == source.encode("utf-8")
    assert parsed.grammar_name
    assert not parsed.has_syntax_errors


@pytest.mark.parametrize(
    ("language", "file_path", "source"),
    LANGUAGE_CASES,
)
def test_repository_extractor_finds_symbols_in_each_supported_language(
    language,
    file_path,
    source,
):
    parsed = RepositoryASTExtractionService().extract_file(
        source=source.encode("utf-8"),
        language=language,
        file_path=file_path,
    )

    assert parsed.path == file_path
    assert parsed.language == language
    assert not parsed.has_syntax_errors
    assert any(symbol.name == "greet" for symbol in parsed.symbols)


def test_typescript_tsx_uses_the_tsx_grammar():
    source = b"const App = () => <div>Hello</div>;\n"

    parsed = ASTParserService().parse_tree(
        source=source,
        language="typescript",
        file_path="App.tsx",
    )

    assert parsed.grammar_name == "typescript-tsx"
    assert not parsed.has_syntax_errors


def test_python_extraction_preserves_qualified_names_docstrings_lines_and_calls():
    source = b"""from services.users import User

class Service:
    \"\"\"Service docs.\"\"\"

    def fetch(self, user_id):
        return User.load(user_id)
"""

    parsed = RepositoryASTExtractionService().extract_file(
        source=source,
        language="python",
        file_path="app/service.py",
    )

    service = next(symbol for symbol in parsed.symbols if symbol.name == "Service")
    fetch = next(symbol for symbol in parsed.symbols if symbol.name == "fetch")

    assert service.kind == SymbolKind.CLASS
    assert service.qualified_name == "Service"
    assert service.start_line == 3
    assert service.docstring == "Service docs."

    assert fetch.kind == SymbolKind.METHOD
    assert fetch.qualified_name == "Service.fetch"
    assert fetch.start_line == 6
    assert "fetch(self, user_id)" in (fetch.signature or "")

    assert len(parsed.imports) == 1
    assert parsed.imports[0].module == "services.users"
    assert parsed.imports[0].imported_names == ("User",)
    assert parsed.imports[0].line == 1

    call = next(
        reference
        for reference in parsed.references
        if reference.relation == DependencyType.CALLS
    )
    assert call.source_qualified_name == "Service.fetch"
    assert call.target_name == "User.load"
    assert call.line == 7


def test_parser_rejects_non_bytes_source():
    with pytest.raises(TypeError, match="bytes"):
        ASTParserService().parse_tree(
            source="def greet(): pass",  # type: ignore[arg-type]
            language="python",
        )


@pytest.mark.parametrize("language", ["", "go", "rust", "unknown"])
def test_parser_rejects_unsupported_or_empty_language(language):
    with pytest.raises(UnsupportedLanguageError):
        ASTParserService().parse_tree(
            source=b"package main",
            language=language,
            file_path="main.go",
        )


def test_repository_extractor_rejects_unsupported_language():
    with pytest.raises(UnsupportedLanguageError):
        RepositoryASTExtractionService().extract_file(
            source=b"fn main() {}",
            language="rust",
            file_path="main.rs",
        )


def test_parser_enforces_configured_file_size_limit(monkeypatch):
    monkeypatch.setattr(settings, "repository_max_file_size_bytes", 4)

    with pytest.raises(ASTParserError, match="maximum file size"):
        ASTParserService().parse_tree(
            source=b"12345",
            language="python",
            file_path="large.py",
        )


def test_parser_reports_syntax_errors_without_fabricating_valid_tree():
    parsed = ASTParserService().parse_tree(
        source=b"def greet(:\n    pass\n",
        language="python",
        file_path="broken.py",
    )

    assert parsed.has_syntax_errors
