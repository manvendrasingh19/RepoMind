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
    """Mutable extraction state for one C source file."""

    symbols: list[ParsedSymbol] = field(default_factory=list)
    references: list[ParsedReference] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)


class CASTExtractor:
    """Extract C functions, structures, types, and dependencies."""

    def extract(self, syntax_tree: ParsedSyntaxTree) -> ParsedFile:
        """Convert a C syntax tree into the common ParsedFile format."""

        if syntax_tree.language != "c":
            raise UnsupportedLanguageError(
                "CASTExtractor only supports C source files."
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
            language="c",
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
        """Find the identifier inside a potentially nested declarator."""

        if node is None:
            return None

        if node.type in {
            "identifier",
            "field_identifier",
            "type_identifier",
        }:
            return node

        inner = node.child_by_field_name("declarator")

        if inner is not None:
            return self._declarator_name(inner)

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

    def _extract_calls(
        self,
        body: Node | None,
        source: bytes,
        source_qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract function calls from one function body."""

        if body is None:
            return

        def visit(node: Node) -> None:
            if node.type == "function_definition":
                return

            if node.type == "call_expression":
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

    def _extract_struct_fields(
        self,
        body: Node,
        source: bytes,
        qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract fields declared inside a C structure."""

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

    def _extract_struct(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str,
    ) -> None:
        """Extract a named struct and its member fields."""

        name_node = node.child_by_field_name("name")
        body_node = node.child_by_field_name("body")

        if name_node is None:
            if body_node is not None and parent_name:
                self._extract_struct_fields(
                    body_node,
                    source,
                    parent_name,
                    context,
                )
            return

        name = self._text(name_node, source)
        qualified_name = (
            f"{parent_name}.{name}" if parent_name else name
        )

        context.symbols.append(
            ParsedSymbol(
                name=name,
                qualified_name=qualified_name,
                kind=SymbolKind.STRUCT,
                signature=self._text(node, source).split("{", 1)[0].strip(),
                docstring=None,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )

        if body_node is not None:
            self._extract_struct_fields(
                body_node,
                source,
                qualified_name,
                context,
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

        enum_name = (
            self._text(name_node, source)
            if name_node is not None
            else ""
        )

        qualified_name = (
            f"{parent_name}.{enum_name}"
            if enum_name and parent_name
            else enum_name or parent_name
        )

        if name_node is not None:
            context.symbols.append(
                ParsedSymbol(
                    name=enum_name,
                    qualified_name=qualified_name,
                    kind=SymbolKind.ENUM,
                    signature=self._text(node, source).split("{", 1)[0].strip(),
                    docstring=None,
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                )
            )

        if body_node is None or not qualified_name:
            return

        for enumerator in body_node.named_children:
            if enumerator.type != "enumerator":
                continue

            constant_node = enumerator.child_by_field_name("name")

            if constant_node is None:
                continue

            name = self._text(constant_node, source)

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=f"{qualified_name}.{name}",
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
    ) -> None:
        """Extract typedef aliases without duplicating named structures."""

        type_node = node.child_by_field_name("type")
        declarator_node = node.child_by_field_name("declarator")

        name_node = self._declarator_name(declarator_node)

        if name_node is None:
            return

        alias_name = self._text(name_node, source)

        underlying_name = (
            type_node.child_by_field_name("name")
            if type_node is not None
            else None
        )

        # A typedef naming an existing structure is not a second symbol
        # when both names are identical.
        if (
            underlying_name is not None
            and self._text(underlying_name, source) == alias_name
        ):
            if type_node.type == "struct_specifier":
                self._extract_struct(
                    type_node,
                    source,
                    context,
                    "",
                )
            elif type_node.type == "enum_specifier":
                self._extract_enum(
                    type_node,
                    source,
                    context,
                    "",
                )
            return

        context.symbols.append(
            ParsedSymbol(
                name=alias_name,
                qualified_name=alias_name,
                kind=SymbolKind.TYPE_ALIAS,
                signature=self._text(node, source).strip(),
                docstring=None,
                start_line=node.start_point.row + 1,
                end_line=node.end_point.row + 1,
            )
        )

        if type_node is None:
            return

        if type_node.type == "struct_specifier":
            self._extract_struct(
                type_node,
                source,
                context,
                alias_name,
            )
        elif type_node.type == "enum_specifier":
            self._extract_enum(
                type_node,
                source,
                context,
                alias_name,
            )

    def _extract_global_declaration(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
    ) -> None:
        """Extract global variables and constants, excluding prototypes."""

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

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=name,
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

    def _contains_function_declarator(self, node: Node) -> bool:
        """Check whether a declarator represents a function prototype."""

        if node.type == "function_declarator":
            return True

        child = node.child_by_field_name("declarator")

        return (
            self._contains_function_declarator(child)
            if child is not None
            else False
        )

    def _visit_declarations(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str = "",
    ) -> None:
        """Recursively extract declarations from a C translation unit."""

        if node.type == "type_definition":
            self._extract_type_alias(
                node,
                source,
                context,
            )
            return

        if node.type == "struct_specifier":
            self._extract_struct(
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

        if node.type == "function_definition":
            declarator = node.child_by_field_name("declarator")
            body = node.child_by_field_name("body")

            name_node = self._declarator_name(declarator)

            if name_node is not None:
                name = self._text(name_node, source)

                context.symbols.append(
                    ParsedSymbol(
                        name=name,
                        qualified_name=name,
                        kind=SymbolKind.FUNCTION,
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
                    name,
                    context,
                )
            return

        if node.type == "declaration":
            self._extract_global_declaration(
                node,
                source,
                context,
            )

        for child in node.named_children:
            self._visit_declarations(
                child,
                source,
                context,
                parent_name,
            )

    def _visit_includes(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
    ) -> None:
        """Extract C preprocessor include directives."""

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
