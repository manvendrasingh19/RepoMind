from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import ClassVar

import tree_sitter_c
import tree_sitter_cpp
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser

from app.core.config import settings
from app.models.dependency import DependencyType
from app.models.symbol import SymbolKind


class ASTParserError(Exception):
    """Base exception for AST parsing errors."""


class UnsupportedLanguageError(ASTParserError):
    """Raised when no supported grammar exists for a language."""


@dataclass(frozen=True)
class ParsedSyntaxTree:
    """A parsed source file and its Tree-sitter syntax tree."""

    language: str
    grammar_name: str
    file_path: str
    source: bytes
    root_node: Node
    has_syntax_errors: bool


@dataclass(frozen=True)
class ParsedSymbol:
    """A language-independent representation of a source-code symbol."""

    name: str
    qualified_name: str
    kind: SymbolKind
    signature: str | None
    docstring: str | None
    start_line: int
    end_line: int


@dataclass(frozen=True)
class ParsedReference:
    """An unresolved relationship between source-code symbols."""

    source_qualified_name: str
    target_name: str
    relation: DependencyType
    line: int


@dataclass(frozen=True)
class ParsedImport:
    """An import statement extracted from a source file."""

    module: str
    imported_names: tuple[str, ...]
    line: int
    aliases: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ParsedFile:
    """Language-independent extraction result for a source file."""

    path: str
    language: str
    symbols: tuple[ParsedSymbol, ...]
    references: tuple[ParsedReference, ...]
    imports: tuple[ParsedImport, ...]
    has_syntax_errors: bool


class ASTParserService:
    """Parse supported source files using Tree-sitter grammars."""

    GRAMMAR_FACTORIES: ClassVar[dict[str, Callable[[], object]]] = {
        "python": tree_sitter_python.language,
        "javascript": tree_sitter_javascript.language,
        "typescript": tree_sitter_typescript.language_typescript,
        "java": tree_sitter_java.language,
        "c": tree_sitter_c.language,
        "cpp": tree_sitter_cpp.language,
    }

    def parse_tree(
        self,
        source: bytes,
        language: str,
        file_path: str = "",
    ) -> ParsedSyntaxTree:
        """Parse source bytes without performing filesystem operations."""

        if not isinstance(source, bytes):
            raise TypeError("Source code must be provided as bytes.")

        if len(source) > settings.repository_max_file_size_bytes:
            raise ASTParserError(
                "Source file exceeds the configured maximum file size."
            )

        normalized_language = language.strip().lower()

        if not normalized_language:
            raise UnsupportedLanguageError(
                "A programming language must be specified."
            )

        grammar_name = normalized_language

        if normalized_language == "typescript":
            extension = PurePosixPath(file_path).suffix.lower()

            if extension == ".tsx":
                grammar_name = "typescript-tsx"
                grammar_factory = tree_sitter_typescript.language_tsx
            else:
                grammar_factory = self.GRAMMAR_FACTORIES["typescript"]
        else:
            grammar_factory = self.GRAMMAR_FACTORIES.get(
                normalized_language
            )

        if grammar_factory is None:
            raise UnsupportedLanguageError(
                f"No Tree-sitter grammar is configured for "
                f"language: {normalized_language}"
            )

        parser = Parser(Language(grammar_factory()))
        tree = parser.parse(source)

        return ParsedSyntaxTree(
            language=normalized_language,
            grammar_name=grammar_name,
            file_path=file_path,
            source=source,
            root_node=tree.root_node,
            has_syntax_errors=tree.root_node.has_error,
        )
