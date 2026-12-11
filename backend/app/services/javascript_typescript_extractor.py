from dataclasses import dataclass, field
from typing import ClassVar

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
    """Mutable extraction state for one JavaScript or TypeScript file."""

    symbols: list[ParsedSymbol] = field(default_factory=list)
    references: list[ParsedReference] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)


class JavaScriptTypeScriptExtractor:
    """Extract symbols, imports, and references from JavaScript and TypeScript."""

    SUPPORTED_LANGUAGES: ClassVar[frozenset[str]] = frozenset({"javascript", "typescript"})

    def extract(self, syntax_tree: ParsedSyntaxTree) -> ParsedFile:
        """Convert a JavaScript or TypeScript syntax tree into ParsedFile."""

        if syntax_tree.language not in self.SUPPORTED_LANGUAGES:
            raise UnsupportedLanguageError(
                "JavaScriptTypeScriptExtractor only supports "
                "JavaScript and TypeScript."
            )

        context = _ExtractionContext()

        self._visit_declarations(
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
            language=syntax_tree.language,
            symbols=tuple(context.symbols),
            references=tuple(context.references),
            imports=tuple(context.imports),
            has_syntax_errors=syntax_tree.has_syntax_errors,
        )

    @staticmethod
    def _text(node: Node, source: bytes) -> str:
        """Return the source text represented by a syntax node."""

        return source[node.start_byte:node.end_byte].decode(
            "utf-8",
            errors="replace",
        )

    def _signature(
        self,
        node: Node,
        body: Node | None,
        source: bytes,
    ) -> str:
        """Extract a declaration header without its function body."""

        end_byte = body.start_byte if body is not None else node.end_byte

        return (
            source[node.start_byte:end_byte]
            .decode("utf-8", errors="replace")
            .strip()
            .rstrip(";")
            .strip()
        )

    def _extract_calls(
        self,
        body: Node | None,
        source: bytes,
        source_qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract function calls and constructor calls from one declaration."""

        if body is None:
            return

        nested_declarations = {
            "class_declaration",
            "function_declaration",
            "method_definition",
            "arrow_function",
            "function_expression",
            "generator_function",
        }

        def visit(node: Node) -> None:
            if node.type in nested_declarations:
                return

            if node.type in {"call_expression", "new_expression"}:
                function_node = (
                    node.child_by_field_name("function")
                    or node.child_by_field_name("constructor")
                )

                if function_node is None and node.named_children:
                    function_node = node.named_children[0]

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

    def _extract_class_heritage(
        self,
        node: Node,
        source: bytes,
        qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract class inheritance and implementation relationships."""

        heritage = next(
            (
                child
                for child in node.named_children
                if child.type == "class_heritage"
            ),
            None,
        )

        if heritage is None:
            return

        for clause in heritage.named_children:
            if clause.type == "extends_clause":
                target_nodes = [
                    child
                    for child in clause.named_children
                ]
                relation = DependencyType.INHERITS

            elif clause.type == "implements_clause":
                target_nodes = [
                    child
                    for child in clause.named_children
                ]
                relation = DependencyType.IMPLEMENTS

            else:
                # JavaScript class heritage uses direct named children
                # instead of separate extends_clause nodes.
                target_nodes = [clause]
                relation = DependencyType.INHERITS

            for target_node in target_nodes:
                context.references.append(
                    ParsedReference(
                        source_qualified_name=qualified_name,
                        target_name=self._text(target_node, source),
                        relation=relation,
                        line=target_node.start_point.row + 1,
                    )
                )

    def _extract_interface_methods(
        self,
        body: Node | None,
        source: bytes,
        interface_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract method signatures declared by a TypeScript interface."""

        if body is None:
            return

        for member in body.named_children:
            if member.type not in {
                "method_signature",
                "abstract_method_signature",
            }:
                continue

            name_node = member.child_by_field_name("name")

            if name_node is None:
                continue

            name = self._text(name_node, source)

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=f"{interface_name}.{name}",
                    kind=SymbolKind.METHOD,
                    signature=self._text(member, source).strip(),
                    docstring=None,
                    start_line=member.start_point.row + 1,
                    end_line=member.end_point.row + 1,
                )
            )

    def _visit_declarations(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str = "",
        parent_kind: SymbolKind | None = None,
    ) -> None:
        """Recursively extract classes, interfaces, functions, and methods."""

        if node.type == "export_statement":
            declaration = node.child_by_field_name("declaration")

            if declaration is not None:
                self._visit_declarations(
                    declaration,
                    source,
                    context,
                    parent_name,
                    parent_kind,
                )
            return

        if node.type == "class_declaration":
            name_node = node.child_by_field_name("name")
            body_node = node.child_by_field_name("body")

            if name_node is None:
                return

            name = self._text(name_node, source)
            qualified_name = (
                f"{parent_name}.{name}" if parent_name else name
            )

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=qualified_name,
                    kind=SymbolKind.CLASS,
                    signature=self._signature(node, body_node, source),
                    docstring=None,
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                )
            )

            self._extract_class_heritage(
                node,
                source,
                qualified_name,
                context,
            )

            if body_node is not None:
                for child in body_node.named_children:
                    self._visit_declarations(
                        child,
                        source,
                        context,
                        qualified_name,
                        SymbolKind.CLASS,
                    )
            return

        if node.type == "interface_declaration":
            name_node = node.child_by_field_name("name")
            body_node = node.child_by_field_name("body")

            if name_node is None:
                return

            name = self._text(name_node, source)
            qualified_name = (
                f"{parent_name}.{name}" if parent_name else name
            )

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=qualified_name,
                    kind=SymbolKind.INTERFACE,
                    signature=self._signature(node, body_node, source),
                    docstring=None,
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                )
            )

            self._extract_interface_methods(
                body_node,
                source,
                qualified_name,
                context,
            )
            return

        if node.type in {
            "function_declaration",
            "method_definition",
        }:
            name_node = node.child_by_field_name("name")
            body_node = node.child_by_field_name("body")

            if name_node is None:
                return

            name = self._text(name_node, source)
            qualified_name = (
                f"{parent_name}.{name}" if parent_name else name
            )

            if node.type == "method_definition" or (
                parent_kind == SymbolKind.CLASS
            ):
                kind = SymbolKind.METHOD
            else:
                kind = SymbolKind.FUNCTION

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=qualified_name,
                    kind=kind,
                    signature=self._signature(node, body_node, source),
                    docstring=None,
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                )
            )

            self._extract_calls(
                body_node,
                source,
                qualified_name,
                context,
            )

            if body_node is not None:
                for child in body_node.named_children:
                    self._visit_declarations(
                        child,
                        source,
                        context,
                        qualified_name,
                        kind,
                    )
            return

        if node.type == "variable_declarator":
            name_node = node.child_by_field_name("name")
            value_node = node.child_by_field_name("value")

            if (
                name_node is not None
                and value_node is not None
                and value_node.type == "arrow_function"
            ):
                name = self._text(name_node, source)
                qualified_name = (
                    f"{parent_name}.{name}" if parent_name else name
                )
                body_node = value_node.child_by_field_name("body")

                context.symbols.append(
                    ParsedSymbol(
                        name=name,
                        qualified_name=qualified_name,
                        kind=SymbolKind.FUNCTION,
                        signature=self._signature(
                            node,
                            body_node,
                            source,
                        ),
                        docstring=None,
                        start_line=node.start_point.row + 1,
                        end_line=node.end_point.row + 1,
                    )
                )

                self._extract_calls(
                    body_node,
                    source,
                    qualified_name,
                    context,
                )

                if body_node is not None:
                    for child in body_node.named_children:
                        self._visit_declarations(
                            child,
                            source,
                            context,
                            qualified_name,
                            SymbolKind.FUNCTION,
                        )
                return

        for child in node.named_children:
            self._visit_declarations(
                child,
                source,
                context,
                parent_name,
                parent_kind,
            )

    def _visit_imports(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
    ) -> None:
        """Extract module imports and preserve their local aliases."""

        if node.type == "import_statement":
            source_node = node.child_by_field_name("source")
            clause = next(
                (
                    child
                    for child in node.named_children
                    if child.type == "import_clause"
                ),
                None,
            )

            module = ""

            if source_node is not None:
                raw_module = self._text(source_node, source)

                if len(raw_module) >= 2:
                    module = raw_module[1:-1]

            imported_names = []
            aliases = []

            if clause is not None:
                for child in clause.named_children:
                    if child.type == "identifier":
                        # Default import.
                        imported_names.append("default")
                        aliases.append(
                            ("default", self._text(child, source))
                        )

                    elif child.type == "named_imports":
                        for specifier in child.named_children:
                            if specifier.type != "import_specifier":
                                continue

                            name_node = specifier.child_by_field_name(
                                "name"
                            )
                            alias_node = specifier.child_by_field_name(
                                "alias"
                            )

                            if name_node is None:
                                continue

                            imported_name = self._text(
                                name_node,
                                source,
                            )
                            imported_names.append(imported_name)

                            if alias_node is not None:
                                aliases.append(
                                    (
                                        imported_name,
                                        self._text(alias_node, source),
                                    )
                                )

                    elif child.type == "namespace_import":
                        name_node = (
                            child.child_by_field_name("name")
                        )

                        if name_node is None and child.named_children:
                            name_node = child.named_children[-1]

                        if name_node is not None:
                            local_name = self._text(
                                name_node,
                                source,
                            )
                            imported_names.append("*")
                            aliases.append(("*", local_name))

            context.imports.append(
                ParsedImport(
                    module=module,
                    imported_names=tuple(imported_names),
                    line=node.start_point.row + 1,
                    aliases=tuple(aliases),
                )
            )

        for child in node.named_children:
            self._visit_imports(child, source, context)
