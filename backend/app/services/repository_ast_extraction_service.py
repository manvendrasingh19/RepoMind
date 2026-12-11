from typing import Protocol

from app.services.ast_parser_service import (
    ASTParserService,
    ParsedFile,
    ParsedSyntaxTree,
    UnsupportedLanguageError,
)
from app.services.c_ast_extractor import CASTExtractor
from app.services.cpp_ast_extractor import CppASTExtractor
from app.services.java_ast_extractor import JavaASTExtractor
from app.services.javascript_typescript_extractor import (
    JavaScriptTypeScriptExtractor,
)
from app.services.python_ast_extractor import PythonASTExtractor


class _LanguageExtractor(Protocol):
    """Interface implemented by every language-specific extractor."""

    def extract(self, syntax_tree: ParsedSyntaxTree) -> ParsedFile:
        """Extract language-independent records from a syntax tree."""
        ...


class RepositoryASTExtractionService:
    """Unified entry point for repository source-code extraction."""

    def __init__(self):
        self.parser = ASTParserService()

        self.extractors: dict[str, _LanguageExtractor] = {
            "python": PythonASTExtractor(),
            "javascript": JavaScriptTypeScriptExtractor(),
            "typescript": JavaScriptTypeScriptExtractor(),
            "java": JavaASTExtractor(),
            "c": CASTExtractor(),
            "cpp": CppASTExtractor(),
        }

    def extract_file(
        self,
        source: bytes,
        language: str,
        file_path: str,
    ) -> ParsedFile:
        """Parse and extract a source file using its language grammar."""

        normalized_language = language.strip().lower()
        extractor = self.extractors.get(normalized_language)

        if extractor is None:
            raise UnsupportedLanguageError(
                f"No AST extractor is configured for language: "
                f"{normalized_language}"
            )

        syntax_tree = self.parser.parse_tree(
            source=source,
            language=normalized_language,
            file_path=file_path,
        )

        return extractor.extract(syntax_tree)
