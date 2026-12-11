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
    """Mutable extraction state for one C++ source file."""

    symbols: list[ParsedSymbol] = field(default_factory=list)
    references: list[ParsedReference] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)


class CppASTExtractor:
    """Extract C++ functions, classes, namespaces, and dependencies."""

    def extract(self, syntax_tree: ParsedSyntaxTree) -> ParsedFile:
        """Convert a C++ syntax tree into the common ParsedFile format."""

        if syntax_tree.language != "cpp":
            raise UnsupportedLanguageError(
                "CppASTExtractor only supports C++ source files."
            )

        context = _ExtractionContext()

        self._visit_declarations(
            syntax_tree.root_node,
            syntax_tree.source,
            context,
        )

        self._visit_includes(
            syntax_tree.root_node,
            syntax_tree.source,
            context,
        )

        return ParsedFile(
            path=syntax_tree.file_path,
            language="cpp",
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

    def _declarator_name(self, node: Node | None) -> Node | None:
        """Find the declared identifier inside a nested declarator."""

        if node is None:
            return None

        if node.type in {
            "identifier",
            "field_identifier",
            "type_identifier",
        }:
            return node

        name_node = node.child_by_field_name("name")

        if name_node is not None:
            return self._declarator_name(name_node)

        declarator_node = node.child_by_field_name("declarator")

        if declarator_node is not None:
            return self._declarator_name(declarator_node)

        if node.type == "qualified_identifier":
            return self._declarator_name(
                node.named_children[-1] if node.named_children else None
            )

        return None

    def _signature(
        self,
        node: Node,
        body: Node | None,
        source: bytes,
    ) -> str:
        """Extract a declaration header without its implementation body."""

        end_byte = body.start_byte if body is not None else node.end_byte

        return (
            source[node.start_byte:end_byte]
            .decode("utf-8", errors="replace")
            .strip()
            .rstrip(";")
            .strip()
        )

    def _contains_function_declarator(self, node: Node) -> bool:
        """Identify function prototypes inside declaration nodes."""

        if node.type == "function_declarator":
            return True

        declarator = node.child_by_field_name("declarator")

        return (
            self._contains_function_declarator(declarator)
            if declarator is not None
            else False
        )

    def _extract_calls(
        self,
        body: Node | None,
        source: bytes,
        source_qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract function calls and object creation from one body."""

        if body is None:
            return

        nested_declarations = {
            "function_definition",
            "class_specifier",
            "struct_specifier",
            "namespace_definition",
        }

        def visit(node: Node) -> None:
            if node.type in nested_declarations:
                return

            if node.type == "call_expression":
                function_node = node.child_by_field_name("function")

                if function_node is not None:
                    context.references.append(
                        ParsedReference(
                            source_qualified_name=source_qualified_name,
                            target_name=self._text(function_node, source),
                            relation=DependencyType.CALLS,
                            line=node.start_point.row + 1,
                        )
                    )

            elif node.type == "new_expression":
                type_node = node.child_by_field_name("type")

                if type_node is not None:
                    context.references.append(
                        ParsedReference(
                            source_qualified_name=source_qualified_name,
                            target_name=self._text(type_node, source),
                            relation=DependencyType.CALLS,
                            line=node.start_point.row + 1,
                        )
                    )

            for child in node.named_children:
                visit(child)

        visit(body)

    def _extract_class_relationships(
        self,
        node: Node,
        source: bytes,
        qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract C++ base-class relationships."""

        base_clause = next(
            (
                child
                for child in node.named_children
                if child.type == "base_class_clause"
            ),
            None,
        )

        if base_clause is None:
            return

        ignored_nodes = {
            "access_specifier",
            "virtual_specifier",
        }

        for base in base_clause.named_children:
            if base.type in ignored_nodes:
                continue

            context.references.append(
                ParsedReference(
                    source_qualified_name=qualified_name,
                    target_name=self._text(base, source),
                    relation=DependencyType.INHERITS,
                    line=base.start_point.row + 1,
                )
            )

    def _extract_fields(
        self,
        body: Node,
        source: bytes,
        qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract member fields from a C++ class or structure."""

        for member in body.named_children:
            if member.type != "field_declaration":
                continue

            for index, child in enumerate(member.children):
                if member.field_name_for_child(index) != "declarator":
                    continue

                name_node = self._declarator_name(child)

                if name_node is None:
                    continue

                name = self._text(name_node, source)

                context.symbols.append(
                    ParsedSymbol(
                        name=name,
                        qualified_name=f"{qualified_name}.{name}",
                        kind=SymbolKind.PROPERTY,
                        signature=self._text(member, source).strip(),
                        docstring=None,
                        start_line=member.start_point.row + 1,
                        end_line=member.end_point.row + 1,
                    )
                )

    def _extract_enum(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str,
    ) -> None:
        """Extract enum declarations and their constants."""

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
                kind=SymbolKind.ENUM,
                signature=self._text(node, source).split("{", 1)[0].strip(),
                docstring=None,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )

        if body_node is None:
            return

        for enumerator in body_node.named_children:
            if enumerator.type != "enumerator":
                continue

            constant_node = enumerator.child_by_field_name("name")

            if constant_node is None:
                continue

            constant_name = self._text(constant_node, source)

            context.symbols.append(
                ParsedSymbol(
                    name=constant_name,
                    qualified_name=f"{qualified_name}.{constant_name}",
                    kind=SymbolKind.CONSTANT,
                    signature=self._text(enumerator, source),
                    docstring=None,
                    start_line=enumerator.start_point.row + 1,
                    end_line=enumerator.end_point.row + 1,
                )
            )

    def _extract_type_alias(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str,
    ) -> None:
        """Extract C-style typedef declarations."""

        type_node = node.child_by_field_name("type")
        declarator_node = node.child_by_field_name("declarator")
        name_node = self._declarator_name(declarator_node)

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
                kind=SymbolKind.TYPE_ALIAS,
                signature=self._text(node, source).strip(),
                docstring=None,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )

        if type_node is not None and type_node.type in {
            "struct_specifier",
            "class_specifier",
        }:
            self._extract_record(
                type_node,
                source,
                context,
                qualified_name,
            )

    def _extract_global_declaration(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str,
    ) -> None:
        """Extract namespace-level variables and constants."""

        is_constant = any(
            child.type == "type_qualifier"
            and "const" in self._text(child, source)
            for child in node.named_children
        )

        for index, child in enumerate(node.children):
            if node.field_name_for_child(index) != "declarator":
                continue

            if self._contains_function_declarator(child):
                continue

            name_node = self._declarator_name(child)

            if name_node is None:
                continue

            name = self._text(name_node, source)
            qualified_name = (
                f"{parent_name}.{name}" if parent_name else name
            )

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=qualified_name,
                    kind=(
                        SymbolKind.CONSTANT
                        if is_constant
                        else SymbolKind.VARIABLE
                    ),
                    signature=self._text(node, source).strip(),
                    docstring=None,
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                )
            )

    def _extract_record(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str,
    ) -> None:
        """Extract a C++ class or structure and its direct fields."""

        name_node = node.child_by_field_name("name")
        body_node = node.child_by_field_name("body")

        if name_node is None:
            return

        name = self._text(name_node, source)
        qualified_name = (
            f"{parent_name}.{name}" if parent_name else name
        )

        kind = (
            SymbolKind.CLASS
            if node.type == "class_specifier"
            else SymbolKind.STRUCT
        )

        context.symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=qualified_name,
                kind=kind,
                signature=(
                    self._text(node, source).split("{", 1)[0].strip()
                ),
                docstring=None,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )

        self._extract_class_relationships(
            node,
            source,
            qualified_name,
            context,
        )

        if body_node is not None:
            self._extract_fields(
                body_node,
                source,
                qualified_name,
                context,
            )

            for member in body_node.named_children:
                if member.type in {
                    "access_specifier",
                    "field_declaration",
                }:
                    continue

                self._visit_declarations(
                    member,
                    source,
                    context,
                    qualified_name,
                    name,
                )

    def _extract_function(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str,
        class_name: str | None,
    ) -> None:
        """Extract free functions, methods, and constructors."""

        declarator = node.child_by_field_name("declarator")
        body = node.child_by_field_name("body")
        name_node = self._declarator_name(declarator)

        if name_node is None:
            return

        name = self._text(name_node, source)

        is_constructor = class_name is not None and name == class_name

        if is_constructor:
            qualified_name = f"{parent_name}.<init>"
            kind = SymbolKind.METHOD
        else:
            qualified_name = (
                f"{parent_name}.{name}" if parent_name else name
            )
            kind = (
                SymbolKind.METHOD
                if class_name is not None
                else SymbolKind.FUNCTION
            )

        context.symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=qualified_name,
                kind=kind,
                signature=self._signature(
                    node,
                    body,
                    source,
                ),
                docstring=None,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )

        self._extract_calls(
            body,
            source,
            qualified_name,
            context,
        )

    def _visit_declarations(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str = "",
        class_name: str | None = None,
    ) -> None:
        """Recursively extract C++ declarations."""

        if node.type == "namespace_definition":
            name_node = node.child_by_field_name("name")
            body_node = node.child_by_field_name("body")

            if body_node is None:
                return

            namespace_name = (
                self._text(name_node, source)
                if name_node is not None
                else ""
            )
            qualified_namespace = (
                f"{parent_name}.{namespace_name}"
                if parent_name and namespace_name
                else namespace_name or parent_name
            )

            for child in body_node.named_children:
                self._visit_declarations(
                    child,
                    source,
                    context,
                    qualified_namespace,
                )
            return

        if node.type in {"class_specifier", "struct_specifier"}:
            self._extract_record(
                node,
                source,
                context,
                parent_name,
            )
            return

        if node.type == "enum_specifier":
            self._extract_enum(
                node,
                source,
                context,
                parent_name,
            )
            return

        if node.type == "type_definition":
            self._extract_type_alias(
                node,
                source,
                context,
                parent_name,
            )
            return

        if node.type == "function_definition":
            self._extract_function(
                node,
                source,
                context,
                parent_name,
                class_name,
            )
            return

        if node.type == "declaration" and class_name is None:
            self._extract_global_declaration(
                node,
                source,
                context,
                parent_name,
            )

        for child in node.named_children:
            self._visit_declarations(
                child,
                source,
                context,
                parent_name,
                class_name,
            )

    def _visit_includes(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
    ) -> None:
        """Extract C++ preprocessor include directives."""

        if node.type == "preproc_include":
            path_node = node.child_by_field_name("path")

            if path_node is not None:
                raw_path = self._text(path_node, source).strip()

                if raw_path.startswith(("<", '"')) and raw_path.endswith(
                    (">", '"')
                ):
                    raw_path = raw_path[1:-1]

                context.imports.append(
                    ParsedImport(
                        module=raw_path,
                        imported_names=(),
                        line=node.start_point.row + 1,
                    )
                )

        for child in node.named_children:
            self._visit_includes(child, source, context)
