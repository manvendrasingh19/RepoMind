from collections import defaultdict
from dataclasses import dataclass

from bson import ObjectId

from app.models.dependency import DependencyType
from app.models.dependency_version import DependencyVersionModel
from app.models.symbol import SymbolKind
from app.models.symbol_version import SymbolVersionModel
from app.services.ast_parser_service import ParsedFile
from app.services.repository_import_resolver import (
    RepositoryImportResolver,
)


@dataclass(frozen=True)
class ImportDependencyResolutionResult:
    """Resolved module imports for one repository snapshot."""

    dependencies: tuple[DependencyVersionModel, ...]
    total_imports: int
    resolved_imports: int
    unresolved_imports: int
    ambiguous_imports: int
    duplicate_edges_removed: int

@dataclass(frozen=True)
class SymbolDependencyResolutionResult:
    """Resolved symbol relationships for one repository snapshot."""

    dependencies: tuple[DependencyVersionModel, ...]
    total_references: int
    resolved_references: int
    unresolved_references: int
    ambiguous_references: int
    duplicate_edges_removed: int


@dataclass(frozen=True)
class _SymbolImportBinding:
    """A locally visible symbol imported from another source file."""

    target_path: str
    imported_name: str

class RepositoryDependencyResolver:
    """Resolve repository imports into snapshot-specific dependencies."""

    def __init__(self):
        self.import_resolver = RepositoryImportResolver()

    def resolve_module_imports(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        parsed_files: tuple[ParsedFile, ...],
        module_symbols: dict[str, SymbolVersionModel],
        repository_paths: set[str],
    ) -> ImportDependencyResolutionResult:
        """Build module-to-module IMPORTS dependencies."""

        dependencies = []
        seen_edges = set()

        total_imports = 0
        resolved_imports = 0
        unresolved_imports = 0
        ambiguous_imports = 0
        duplicate_edges_removed = 0

        for parsed_file in parsed_files:
            source_module = module_symbols.get(parsed_file.path)

            if source_module is None:
                raise ValueError(
                    f"Missing module symbol for {parsed_file.path}."
                )

            if (
                source_module.repository_id != repository_id
                or source_module.scan_id != scan_id
            ):
                raise ValueError(
                    "Source module belongs to another repository snapshot."
                )

            resolved_by_key = {
                (item.module, item.line): item
                for item in self.import_resolver.resolve_file_imports(
                    parsed_file,
                    repository_paths,
                )
            }

            for imported in parsed_file.imports:
                total_imports += 1

                resolved = resolved_by_key.get(
                    (imported.module, imported.line)
                )

                if resolved is None:
                    unresolved_imports += 1
                    continue

                # Multiple matching files are ambiguous and must not
                # create speculative dependency edges.
                if len(resolved.paths) != 1:
                    ambiguous_imports += 1
                    continue

                target_path = resolved.paths[0]
                target_module = module_symbols.get(target_path)

                # A file that cannot be represented by an AST module
                # is not included as a dependency endpoint.
                if target_module is None:
                    unresolved_imports += 1
                    continue

                if (
                    target_module.repository_id != repository_id
                    or target_module.scan_id != scan_id
                ):
                    raise ValueError(
                        "Target module belongs to another repository snapshot."
                    )

                edge_key = (
                    source_module.id,
                    target_module.id,
                    DependencyType.IMPORTS.value,
                )

                if edge_key in seen_edges:
                    duplicate_edges_removed += 1
                    continue

                seen_edges.add(edge_key)

                dependencies.append(
                    DependencyVersionModel(
                        repository_id=repository_id,
                        scan_id=scan_id,
                        source_symbol_version_id=source_module.id,
                        target_symbol_version_id=target_module.id,
                        relation=DependencyType.IMPORTS,
                        source_file_version_id=source_module.file_version_id,
                        target_file_version_id=target_module.file_version_id,
                    )
                )

                resolved_imports += 1

        return ImportDependencyResolutionResult(
            dependencies=tuple(dependencies),
            total_imports=total_imports,
            resolved_imports=resolved_imports,
            unresolved_imports=unresolved_imports,
            ambiguous_imports=ambiguous_imports,
            duplicate_edges_removed=duplicate_edges_removed,
        )
    @staticmethod
    def _symbol_candidates(
        path: str,
        name: str,
        symbols_by_path: dict[str, list[SymbolVersionModel]],
        allowed_kinds: set[SymbolKind],
    ) -> list[SymbolVersionModel]:
        """Find symbols by declaration name within one source file."""

        normalized_name = name.replace("::", ".")

        return [
            symbol
            for symbol in symbols_by_path.get(path, [])
            if symbol.kind in allowed_kinds
            and (
                symbol.name == name
                or symbol.qualified_name == normalized_name
            )
        ]

    def _build_import_bindings(
        self,
        parsed_file: ParsedFile,
        repository_paths: set[str],
    ) -> tuple[
        dict[str, list[_SymbolImportBinding]],
        dict[str, list[str]],
        list[str],
    ]:
        """Build local names and module aliases from resolvable imports."""

        symbol_bindings: dict[
            str, list[_SymbolImportBinding]
        ] = defaultdict(list)

        module_aliases: dict[str, list[str]] = defaultdict(list)
        wildcard_paths: list[str] = []

        resolved_imports = self.import_resolver.resolve_file_imports(
            parsed_file,
            repository_paths,
        )

        for resolved in resolved_imports:
            if len(resolved.paths) != 1:
                continue

            target_path = resolved.paths[0]

            alias_map = dict(resolved.aliases)

            if "*" in resolved.imported_names:
                namespace_alias = alias_map.get("*")

                if namespace_alias:
                    module_aliases[namespace_alias].append(target_path)
                else:
                    wildcard_paths.append(target_path)

                continue

            if not resolved.imported_names:
                module_alias = alias_map.get(resolved.module)

                if module_alias:
                    module_aliases[module_alias].append(target_path)

                if parsed_file.language in {"c", "cpp"}:
                    wildcard_paths.append(target_path)

                module_aliases[resolved.module].append(target_path)
                module_aliases[
                    resolved.module.rsplit(".", 1)[-1]
                ].append(target_path)

                continue

            for imported_name in resolved.imported_names:
                local_name = alias_map.get(
                    imported_name,
                    imported_name,
                )

                # A default export cannot safely be mapped to a declaration
                # until the extractor records explicit export metadata.
                if imported_name == "default":
                    continue

                symbol_bindings[local_name].append(
                    _SymbolImportBinding(
                        target_path=target_path,
                        imported_name=imported_name,
                    )
                )

        return symbol_bindings, module_aliases, wildcard_paths

    def resolve_symbol_references(
        self,
        repository_id: ObjectId,
        scan_id: ObjectId,
        parsed_files: tuple[ParsedFile, ...],
        symbols: list[SymbolVersionModel],
        module_symbols: dict[str, SymbolVersionModel],
        repository_paths: set[str],
    ) -> SymbolDependencyResolutionResult:
        """Resolve calls, inheritance, and implementation references."""

        symbols_by_path: dict[str, list[SymbolVersionModel]] = defaultdict(list)
        symbols_by_qualified_name: dict[
            str, list[SymbolVersionModel]
        ] = defaultdict(list)

        file_paths_by_id = {
            module.file_version_id: path
            for path, module in module_symbols.items()
        }

        for symbol in symbols:
            if (
                symbol.repository_id != repository_id
                or symbol.scan_id != scan_id
            ):
                raise ValueError(
                    "Symbol belongs to another repository snapshot."
                )

            path = file_paths_by_id.get(symbol.file_version_id)

            if path is None:
                raise ValueError(
                    f"Missing file path for symbol {symbol.qualified_name}."
                )

            if symbol.kind == SymbolKind.MODULE:
                continue

            symbols_by_path[path].append(symbol)
            symbols_by_qualified_name[
                symbol.qualified_name.replace("::", ".")
            ].append(symbol)

        dependencies = []
        seen_edges = set()

        total_references = 0
        resolved_references = 0
        unresolved_references = 0
        ambiguous_references = 0
        duplicate_edges_removed = 0

        for parsed_file in parsed_files:
            source_symbols = symbols_by_path.get(parsed_file.path, [])

            (
                symbol_bindings,
                module_aliases,
                wildcard_paths,
            ) = self._build_import_bindings(
                parsed_file,
                repository_paths,
            )

            class_symbols = [
                symbol
                for symbol in source_symbols
                if symbol.kind in {
                    SymbolKind.CLASS,
                    SymbolKind.STRUCT,
                }
            ]

            for reference in parsed_file.references:
                total_references += 1

                source_candidates = [
                    symbol
                    for symbol in source_symbols
                    if symbol.qualified_name
                    == reference.source_qualified_name
                    and symbol.start_line <= reference.line <= symbol.end_line
                ]

                if len(source_candidates) != 1:
                    unresolved_references += 1
                    continue

                source_symbol = source_candidates[0]

                allowed_kinds = {
                    DependencyType.CALLS: {
                        SymbolKind.FUNCTION,
                        SymbolKind.METHOD,
                        SymbolKind.CLASS,
                        SymbolKind.STRUCT,
                    },
                    DependencyType.INHERITS: {
                        SymbolKind.CLASS,
                        SymbolKind.STRUCT,
                        SymbolKind.TYPE_ALIAS,
                    },
                    DependencyType.IMPLEMENTS: {
                        SymbolKind.INTERFACE,
                        SymbolKind.CLASS,
                    },
                    DependencyType.REFERENCES: set(SymbolKind) - {
                        SymbolKind.MODULE,
                    },
                }.get(reference.relation, set())

                if not allowed_kinds:
                    unresolved_references += 1
                    continue

                target = reference.target_name.strip()
                candidates: list[SymbolVersionModel] = []

                # Explicitly qualified names can be matched across files
                # without relying on ambiguous global name matching.
                normalized_target = target.replace("::", ".")

                if "." in normalized_target and not target.startswith(
                    ("self.", "cls.", "this.", "super.")
                ):
                    global_candidates = [
                        symbol
                        for symbol in symbols_by_qualified_name.get(
                            normalized_target, []
                        )
                        if symbol.kind in allowed_kinds
                    ]

                    if global_candidates:
                        candidates = global_candidates

                # Resolve methods on the current Python/JavaScript class.
                if not candidates and target.startswith(
                    ("self.", "cls.", "this.")
                ):
                    method_name = target.rsplit(".", 1)[-1]

                    enclosing_classes = [
                        symbol
                        for symbol in class_symbols
                        if source_symbol.qualified_name.startswith(
                            symbol.qualified_name + "."
                        )
                    ]

                    if enclosing_classes:
                        enclosing_class = max(
                            enclosing_classes,
                            key=lambda symbol: len(symbol.qualified_name),
                        )

                        candidates = self._symbol_candidates(
                            parsed_file.path,
                            f"{enclosing_class.qualified_name}.{method_name}",
                            symbols_by_path,
                            allowed_kinds,
                        )

                # Resolve an explicitly imported namespace or module alias.
                if not candidates and "." in target:
                    prefix, suffix = target.rsplit(".", 1)

                    for target_path in module_aliases.get(prefix, []):
                        candidates.extend(
                            self._symbol_candidates(
                                target_path,
                                suffix,
                                symbols_by_path,
                                allowed_kinds,
                            )
                        )

                # Resolve a named import or alias.
                if not candidates and "." not in target:
                    for binding in symbol_bindings.get(target, []):
                        candidates.extend(
                            self._symbol_candidates(
                                binding.target_path,
                                binding.imported_name,
                                symbols_by_path,
                                allowed_kinds,
                            )
                        )

                # Resolve declarations in the same source file.
                if not candidates and "." not in target:
                    candidates = [
                        symbol
                        for symbol in source_symbols
                        if symbol.name == target
                        and symbol.kind in allowed_kinds
                    ]

                # For C/C++ includes and wildcard imports, consider
                # declarations from explicitly imported repository files.
                if not candidates and "." not in target:
                    for target_path in wildcard_paths:
                        candidates.extend(
                            self._symbol_candidates(
                                target_path,
                                target,
                                symbols_by_path,
                                allowed_kinds,
                            )
                        )

                # Fully qualified C++ names and Java package names
                # must resolve uniquely across the indexed repository.
                if not candidates and (
                    "." in normalized_target
                    or "::" in target
                ):
                    candidates = [
                        symbol
                        for symbol in symbols_by_qualified_name.get(
                            normalized_target, []
                        )
                        if symbol.kind in allowed_kinds
                    ]

                unique_candidates = {
                    candidate.id: candidate
                    for candidate in candidates
                }

                if not unique_candidates:
                    unresolved_references += 1
                    continue

                if len(unique_candidates) != 1:
                    ambiguous_references += 1
                    continue

                target_symbol = next(iter(unique_candidates.values()))

                if source_symbol.id == target_symbol.id:
                    unresolved_references += 1
                    continue

                edge_key = (
                    source_symbol.id,
                    target_symbol.id,
                    reference.relation.value,
                )

                if edge_key in seen_edges:
                    duplicate_edges_removed += 1
                    continue

                seen_edges.add(edge_key)

                dependencies.append(
                    DependencyVersionModel(
                        repository_id=repository_id,
                        scan_id=scan_id,
                        source_symbol_version_id=source_symbol.id,
                        target_symbol_version_id=target_symbol.id,
                        relation=reference.relation,
                        source_file_version_id=source_symbol.file_version_id,
                        target_file_version_id=target_symbol.file_version_id,
                    )
                )

                resolved_references += 1

        return SymbolDependencyResolutionResult(
            dependencies=tuple(dependencies),
            total_references=total_references,
            resolved_references=resolved_references,
            unresolved_references=unresolved_references,
            ambiguous_references=ambiguous_references,
            duplicate_edges_removed=duplicate_edges_removed,
        )
