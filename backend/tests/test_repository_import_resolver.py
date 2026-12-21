import pytest

from app.services.ast_parser_service import ParsedFile, ParsedImport
from app.services.repository_import_resolver import RepositoryImportResolver

pytestmark = pytest.mark.unit


def _parsed_file(
    path: str,
    language: str,
    *imports: ParsedImport,
) -> ParsedFile:
    return ParsedFile(
        path=path,
        language=language,
        symbols=(),
        references=(),
        imports=tuple(imports),
        has_syntax_errors=False,
    )


def test_resolves_python_module_to_repository_file():
    parsed = _parsed_file(
        "src/main.py",
        "python",
        ParsedImport(
            module="services.users",
            imported_names=("User",),
            line=1,
        ),
    )

    result = RepositoryImportResolver().resolve_file_imports(
        parsed,
        {"src/main.py", "src/services/users.py"},
    )

    assert len(result) == 1
    assert result[0].paths == ("src/services/users.py",)
    assert result[0].imported_names == ("User",)


def test_python_import_keeps_ambiguous_module_matches_explicit():
    parsed = _parsed_file(
        "src/main.py",
        "python",
        ParsedImport(
            module="services.users",
            imported_names=("User",),
            line=1,
        ),
    )

    result = RepositoryImportResolver().resolve_file_imports(
        parsed,
        {
            "src/main.py",
            "src/services/users.py",
            "other/services/users.py",
        },
    )

    assert len(result) == 1
    assert result[0].paths == (
        "other/services/users.py",
        "src/services/users.py",
    )


def test_resolves_relative_typescript_import_using_file_extension():
    parsed = _parsed_file(
        "src/pages/index.tsx",
        "typescript",
        ParsedImport(
            module="../components/Button",
            imported_names=("Button",),
            line=1,
        ),
    )

    result = RepositoryImportResolver().resolve_file_imports(
        parsed,
        {
            "src/pages/index.tsx",
            "src/components/Button.tsx",
        },
    )

    assert len(result) == 1
    assert result[0].paths == ("src/components/Button.tsx",)


def test_does_not_resolve_bare_javascript_package_imports():
    parsed = _parsed_file(
        "src/index.js",
        "javascript",
        ParsedImport(
            module="react",
            imported_names=("useState",),
            line=1,
        ),
    )

    result = RepositoryImportResolver().resolve_file_imports(
        parsed,
        {"src/index.js", "node_modules/react/index.js"},
    )

    assert result == ()


def test_resolves_java_type_import_to_source_file():
    parsed = _parsed_file(
        "src/main/java/demo/Main.java",
        "java",
        ParsedImport(
            module="com.example",
            imported_names=("Widget",),
            line=3,
        ),
    )

    result = RepositoryImportResolver().resolve_file_imports(
        parsed,
        {
            "src/main/java/demo/Main.java",
            "src/main/java/com/example/Widget.java",
        },
    )

    assert len(result) == 1
    assert result[0].paths == ("src/main/java/com/example/Widget.java",)


def test_resolves_c_header_relative_to_source_directory():
    parsed = _parsed_file(
        "src/main.c",
        "c",
        ParsedImport(
            module="include/api.h",
            imported_names=(),
            line=1,
        ),
    )

    result = RepositoryImportResolver().resolve_file_imports(
        parsed,
        {"src/main.c", "src/include/api.h"},
    )

    assert len(result) == 1
    assert result[0].paths == ("src/include/api.h",)


def test_c_header_basename_fallback_requires_unique_match():
    resolver = RepositoryImportResolver()
    parsed = _parsed_file(
        "src/main.c",
        "c",
        ParsedImport(
            module="common.h",
            imported_names=(),
            line=1,
        ),
    )

    unique = resolver.resolve_file_imports(
        parsed,
        {"src/main.c", "include/common.h"},
    )
    ambiguous = resolver.resolve_file_imports(
        parsed,
        {
            "src/main.c",
            "include/common.h",
            "vendor/common.h",
        },
    )

    assert len(unique) == 1
    assert unique[0].paths == ("include/common.h",)
    assert ambiguous == ()


def test_unsupported_language_does_not_create_import_edges():
    parsed = _parsed_file(
        "src/main.go",
        "go",
        ParsedImport(
            module="example/internal",
            imported_names=(),
            line=1,
        ),
    )

    assert (
        RepositoryImportResolver().resolve_file_imports(
            parsed,
            {"src/main.go", "internal/service.go"},
        )
        == ()
    )
