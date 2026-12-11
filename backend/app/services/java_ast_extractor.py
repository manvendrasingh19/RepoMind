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
    """Mutable extraction state for one Java source file."""

    symbols: list[ParsedSymbol] = field(default_factory=list)
    references: list[ParsedReference] = field(default_factory=list)
    imports: list[ParsedImport] = field(default_factory=list)


class JavaASTExtractor:
    """Extract Java declarations, imports, and relationships."""

    def extract(self, syntax_tree: ParsedSyntaxTree) -> ParsedFile:
        """Convert a Java syntax tree into the common ParsedFile format."""

        if syntax_tree.language != "java":
            raise UnsupportedLanguageError(
                "JavaASTExtractor only supports Java source files."
            )

        context = _ExtractionContext()
        package_name = self._extract_package(
            syntax_tree.root_node,
            syntax_tree.source,
        )

        self._visit_declarations(
            syntax_tree.root_node,
            syntax_tree.source,
            context,
            parent_name=package_name,
        )

        self._visit_imports(
            syntax_tree.root_node,
            syntax_tree.source,
            context,
        )

        return ParsedFile(
            path=syntax_tree.file_path,
            language="java",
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

    def _extract_package(self, root: Node, source: bytes) -> str:
        """Extract the package declaration for fully qualified names."""

        for child in root.named_children:
            if child.type == "package_declaration":
                return ".".join(
                    self._text(node, source)
                    for node in child.named_children
                )

        return ""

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

    def _extract_class_relationships(
        self,
        node: Node,
        source: bytes,
        qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract superclass and implemented-interface relationships."""

        superclass = node.child_by_field_name("superclass")

        if superclass is not None:
            for target in superclass.named_children:
                context.references.append(
                    ParsedReference(
                        source_qualified_name=qualified_name,
                        target_name=self._text(target, source),
                        relation=DependencyType.INHERITS,
                        line=target.start_point.row + 1,
                    )
                )

        interfaces = node.child_by_field_name("interfaces")

        if interfaces is not None:
            for type_list in interfaces.named_children:
                for target in type_list.named_children:
                    context.references.append(
                        ParsedReference(
                            source_qualified_name=qualified_name,
                            target_name=self._text(target, source),
                            relation=DependencyType.IMPLEMENTS,
                            line=target.start_point.row + 1,
                        )
                    )

    def _extract_calls(
        self,
        body: Node | None,
        source: bytes,
        source_qualified_name: str,
        context: _ExtractionContext,
    ) -> None:
        """Extract method invocations and object creation expressions."""

        if body is None:
            return

        nested_declarations = {
            "class_declaration",
            "interface_declaration",
            "enum_declaration",
            "method_declaration",
            "constructor_declaration",
        }

        def visit(node: Node) -> None:
            if node.type in nested_declarations:
                return

            if node.type == "method_invocation":
                name_node = node.child_by_field_name("name")
                object_node = node.child_by_field_name("object")

                if name_node is not None:
                    target_name = self._text(name_node, source)

                    if object_node is not None:
                        target_name = (
                            f"{self._text(object_node, source)}."
                            f"{target_name}"
                        )

                    context.references.append(
                        ParsedReference(
                            source_qualified_name=source_qualified_name,
                            target_name=target_name,
                            relation=DependencyType.CALLS,
                            line=node.start_point.row + 1,
                        )
                    )

            elif node.type == "object_creation_expression":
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

    def _visit_declarations(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
        parent_name: str = "",
    ) -> None:
        """Recursively extract classes, interfaces, enums, and methods."""

        declaration_kinds = {
            "class_declaration": SymbolKind.CLASS,
            "interface_declaration": SymbolKind.INTERFACE,
            "enum_declaration": SymbolKind.ENUM,
        }

        if node.type in declaration_kinds:
            name_node = node.child_by_field_name("name")
            body_node = node.child_by_field_name("body")

            if name_node is None or body_node is None:
                return

            name = self._text(name_node, source)
            qualified_name = (
                f"{parent_name}.{name}" if parent_name else name
            )

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=qualified_name,
                    kind=declaration_kinds[node.type],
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

            if node.type in {
                "class_declaration",
                "enum_declaration",
            }:
                self._extract_class_relationships(
                    node,
                    source,
                    qualified_name,
                    context,
                )

            for child in body_node.named_children:
                self._visit_declarations(
                    child,
                    source,
                    context,
                    qualified_name,
                )
            return

        if node.type == "method_declaration":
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
                    kind=SymbolKind.METHOD,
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
                    )
            return

        if node.type == "constructor_declaration":
            name_node = node.child_by_field_name("name")
            body_node = node.child_by_field_name("body")

            if name_node is None:
                return

            name = self._text(name_node, source)
            qualified_name = (
                f"{parent_name}.<init>"
                if parent_name
                else f"{name}.<init>"
            )

            context.symbols.append(
                ParsedSymbol(
                    name=name,
                    qualified_name=qualified_name,
                    kind=SymbolKind.METHOD,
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
            return

        for child in node.named_children:
            self._visit_declarations(
                child,
                source,
                context,
                parent_name,
            )

    def _visit_imports(
        self,
        node: Node,
        source: bytes,
        context: _ExtractionContext,
    ) -> None:
        """Extract regular, static, and wildcard Java imports."""

        if node.type == "import_declaration":
            raw_import = self._text(node, source).strip()

            import_value = (
                raw_import[len("import"):].strip().rstrip(";").strip()
            )

            if import_value.startswith("static "):
                import_value = import_value[len("static "):].strip()

            parts = import_value.rsplit(".", 1)

            if len(parts) == 1:
                module = ""
                imported_names = (parts[0],)
            elif parts[1] == "*":
                module = parts[0]
                imported_names = ("*",)
            else:
                module = parts[0]
                imported_names = (parts[1],)

            context.imports.append(
                ParsedImport(
                    module=module,
                    imported_names=imported_names,
                    line=node.start_point.row + 1,
                )
            )

        for child in node.named_children:
            self._visit_imports(child, source, context)
