import ast
from dataclasses import dataclass, field

from tree_sitter import Node

from app.models.dependency import DependencyType
from app.models.symbol import SymbolKind
from app.services.ast_parser_service import (
    ParsedFile,
    ParsedImport,
    ParsedReference,
    ParsedSymbol,
    ParsedSyntaxTree,
    UnsupportedLanguageError,
)


@dataclass
class _ExtractionContext:
    """Mutable state used during one Python file extraction."""

    symbols: list[ParsedSymbol] = field(default_factory=list)
    references: list[ParsedReference] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)


class PythonASTExtractor:
    """Extract symbols, imports, and references from Python syntax trees."""

    def extract(self, syntax_tree: ParsedSyntaxTree) -> ParsedFile:
        """Convert a Python syntax tree into a language-independent result."""

        if syntax_tree.language != "python":
            raise UnsupportedLanguageError(
                "PythonASTExtractor only supports Python source files."
            )

        context = _ExtractionContext()

        self._visit_definitions(
            syntax_tree.root_node,
            syntax_tree.source,
            context,
        )

        self._visit_imports(
            syntax_tree.root_node,
            syntax_tree.source,
            context,
        )

        return ParsedFile(
            path=syntax_tree.file_path,
            language="python",
            symbols=tuple(context.symbols),
            references=tuple(context.references),
            imports=tuple(context.imports),
            has_syntax_errors=syntax_tree.has_syntax_errors,
        )

    @staticmethod
    def _text(node: Node, source: bytes) -> str:
        """Read the exact source text covered by a syntax node."""

        return source[node.start_byte:node.end_byte].decode(
            "utf-8",
            errors="replace",
        )

    def _definition_signature(
        self,
        node: Node,
        body: Node,
        source: bytes,
    ) -> str:
        """Extract the declaration header without its implementation body."""

        header = source[node.start_byte:body.start_byte]

        return (
            header.decode("utf-8", errors="replace")
            .strip()
            .rstrip(":")
            .strip()
        )

    def _extract_docstring(
        self,
        body: Node | None,
        source: bytes,
    ) -> str | None:
        """Extract a declaration's leading Python docstring."""

        if body is None or not body.named_children:
            return None

        first_statement = body.named_children[0]

        if first_statement.type != "expression_statement":
            return None

        if not first_statement.named_children:
            return None

        string_node = first_statement.named_children[0]

        if string_node.type not in {"string", "concatenated_string"}:
            return None

        raw_value = self._text(string_node, source)

        try:
            value = ast.literal_eval(raw_value)
        except (SyntaxError, ValueError):
            return raw_value

        return value if isinstance(value, str) else None

    def _extract_calls(
        self,
        body: Node | None,
        source: bytes,
        source_qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract calls belonging to one definition, excluding nested ones."""

        if body is None:
            return

        def visit(node: Node) -> None:
            if node.type in {
                "function_definition",
                "class_definition",
            }:
                return

            if node.type == "call":
                function_node = node.child_by_field_name("function")

                if function_node is not None:
                    context.references.append(
                        ParsedReference(
                            source_qualified_name=source_qualified_name,
                            target_name=self._text(
                                function_node,
                                source,
                            ),
                            relation=DependencyType.CALLS,
                            line=node.start_point.row + 1,
                        )
                    )

            for child in node.named_children:
                visit(child)

        visit(body)

    def _extract_class_bases(
        self,
        node: Node,
        source: bytes,
        qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract inheritance relationships from a class declaration."""

        superclass_node = node.child_by_field_name("superclasses")

        if superclass_node is None:
            return

        for base_node in superclass_node.named_children:
            context.references.append(
                ParsedReference(
                    source_qualified_name=qualified_name,
                    target_name=self._text(base_node, source),
                    relation=DependencyType.INHERITS,
                    line=base_node.start_point.row + 1,
                )
            )

    def _visit_definitions(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str = "",
        parent_kind: SymbolKind | None = None,
    ) -> None:
        """Recursively extract classes, functions, and methods."""

        if node.type not in {
            "class_definition",
            "function_definition",
        }:
            for child in node.named_children:
                self._visit_definitions(
                    child,
                    source,
                    context,
                    parent_name,
                    parent_kind,
                )
            return

        name_node = node.child_by_field_name("name")
        body_node = node.child_by_field_name("body")

        if name_node is None or body_node is None:
            return

        name = self._text(name_node, source)
        qualified_name = (
            f"{parent_name}.{name}" if parent_name else name
        )

        if node.type == "class_definition":
            kind = SymbolKind.CLASS
        elif parent_kind == SymbolKind.CLASS:
            kind = SymbolKind.METHOD
        else:
            kind = SymbolKind.FUNCTION

        context.symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=qualified_name,
                kind=kind,
                signature=self._definition_signature(
                    node,
                    body_node,
                    source,
                ),
                docstring=self._extract_docstring(
                    body_node,
                    source,
                ),
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )

        if kind == SymbolKind.CLASS:
            self._extract_class_bases(
                node,
                source,
                qualified_name,
                context,
            )

        if kind in {
            SymbolKind.FUNCTION,
            SymbolKind.METHOD,
        }:
            self._extract_calls(
                body_node,
                source,
                qualified_name,
                context,
            )

        for child in body_node.named_children:
            self._visit_definitions(
                child,
                source,
                context,
                qualified_name,
                kind,
            )

    def _visit_imports(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
    ) -> None:
        """Extract Python imports while preserving explicit aliases."""

        if node.type == "import_from_statement":
            module_node = node.child_by_field_name("module_name")

            module = (
                self._text(module_node, source)
                if module_node is not None
                else ""
            )

            imported_names = []
            aliases = []

            for child in node.named_children:
                if child == module_node:
                    continue

                if child.type == "aliased_import":
                    names = child.named_children

                    if not names:
                        continue

                    original_name = self._text(names[0], source)
                    imported_names.append(original_name)

                    if len(names) > 1:
                        alias = self._text(names[1], source)
                        aliases.append((original_name, alias))

                elif child.type == "wildcard_import":
                    imported_names.append("*")

                else:
                    imported_names.append(
                        self._text(child, source)
                    )

            context.imports.append(
                ParsedImport(
                    module=module,
                    imported_names=tuple(imported_names),
                    line=node.start_point.row + 1,
                    aliases=tuple(aliases),
                )
            )

        elif node.type == "import_statement":
            for child in node.named_children:
                if child.type == "aliased_import":
                    names = child.named_children

                    if not names:
                        continue

                    original_name = self._text(names[0], source)
                    aliases = ()

                    if len(names) > 1:
                        alias = self._text(names[1], source)
                        aliases = ((original_name, alias),)

                    context.imports.append(
                        ParsedImport(
                            module=original_name,
                            imported_names=(),
                            line=node.start_point.row + 1,
                            aliases=aliases,
                        )
                    )

                else:
                    context.imports.append(
                        ParsedImport(
                            module=self._text(child, source),
                            imported_names=(),
                            line=node.start_point.row + 1,
                        )
                    )

        for child in node.named_children:
            self._visit_imports(child, source, context)
