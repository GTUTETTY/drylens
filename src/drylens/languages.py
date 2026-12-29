"""Tree-sitter language registry and per-language AST grammar specs."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import tree_sitter_kotlin
import tree_sitter_python
import tree_sitter_swift
import tree_sitter_typescript
from tree_sitter import Language, Parser

from drylens.models import LanguageId


@dataclass(frozen=True)
class LanguageSpec:
    lang_id: LanguageId
    extensions: tuple[str, ...]
    string_nodes: frozenset[str]
    number_nodes: frozenset[str]
    ignored_ancestor_nodes: frozenset[str]
    identifier_nodes: frozenset[str]
    interpolated_child_nodes: frozenset[str]
    function_nodes: frozenset[str]
    comment_nodes: frozenset[str]


SPECS: dict[LanguageId, LanguageSpec] = {
    "typescript": LanguageSpec(
        lang_id="typescript",
        extensions=(".ts", ".mts", ".cts"),
        string_nodes=frozenset({"string", "template_string"}),
        number_nodes=frozenset({"number"}),
        ignored_ancestor_nodes=frozenset(
            {
                "import_statement",
                "export_statement",
                "type_annotation",
                "type_alias_declaration",
                "interface_declaration",
                "literal_type",
                "enum_declaration",
            }
        ),
        identifier_nodes=frozenset({"identifier", "shorthand_property_identifier"}),
        interpolated_child_nodes=frozenset({"template_substitution"}),
        function_nodes=frozenset({"function_declaration", "arrow_function", "method_definition"}),
        comment_nodes=frozenset({"comment"}),
    ),
    "tsx": LanguageSpec(
        lang_id="tsx",
        extensions=(".tsx",),
        string_nodes=frozenset({"string", "template_string"}),
        number_nodes=frozenset({"number"}),
        ignored_ancestor_nodes=frozenset(
            {
                "import_statement",
                "type_annotation",
                "type_alias_declaration",
                "interface_declaration",
                "literal_type",
                "enum_declaration",
            }
        ),
        identifier_nodes=frozenset({"identifier", "shorthand_property_identifier"}),
        interpolated_child_nodes=frozenset({"template_substitution"}),
        function_nodes=frozenset({"function_declaration", "arrow_function", "method_definition"}),
        comment_nodes=frozenset({"comment"}),
    ),
    "python": LanguageSpec(
        lang_id="python",
        extensions=(".py",),
        string_nodes=frozenset({"string"}),
        number_nodes=frozenset({"integer", "float"}),
        ignored_ancestor_nodes=frozenset(
            {
                "import_statement",
                "import_from_statement",
                "type",
            }
        ),
        identifier_nodes=frozenset({"identifier"}),
        interpolated_child_nodes=frozenset({"interpolation"}),
        function_nodes=frozenset({"function_definition"}),
        comment_nodes=frozenset({"comment"}),
    ),
    "swift": LanguageSpec(
        lang_id="swift",
        extensions=(".swift",),
        string_nodes=frozenset({"line_string_literal", "multi_line_string_literal"}),
        number_nodes=frozenset({"integer_literal", "real_literal", "hex_literal"}),
        ignored_ancestor_nodes=frozenset(
            {
                "import_declaration",
                "type_annotation",
                "typealias_declaration",
                "enum_entry",
            }
        ),
        identifier_nodes=frozenset({"simple_identifier"}),
        interpolated_child_nodes=frozenset({"interpolated_expression"}),
        function_nodes=frozenset({"function_declaration"}),
        comment_nodes=frozenset({"comment", "multiline_comment"}),
    ),
    "kotlin": LanguageSpec(
        lang_id="kotlin",
        extensions=(".kt", ".kts"),
        string_nodes=frozenset({"string_literal"}),
        number_nodes=frozenset(
            {"number_literal", "float_literal", "unsigned_literal", "hex_literal"}
        ),
        ignored_ancestor_nodes=frozenset(
            {
                "import",
                "package_header",
                "user_type",
                "type_alias",
                "enum_entry",
            }
        ),
        identifier_nodes=frozenset({"identifier", "simple_identifier"}),
        interpolated_child_nodes=frozenset({"interpolation"}),
        function_nodes=frozenset({"function_declaration"}),
        comment_nodes=frozenset({"line_comment", "multiline_comment", "comment"}),
    ),
}

EXTENSION_TO_LANGUAGE: dict[str, LanguageId] = {
    ext: spec.lang_id for spec in SPECS.values() for ext in spec.extensions
}

SHORT_NAME_ALIASES: dict[str, tuple[LanguageId, ...]] = {
    "ts": ("typescript", "tsx"),
    "typescript": ("typescript",),
    "tsx": ("tsx",),
    "py": ("python",),
    "python": ("python",),
    "swift": ("swift",),
    "kt": ("kotlin",),
    "kotlin": ("kotlin",),
}


def detect_language(path: Path) -> LanguageId | None:
    return EXTENSION_TO_LANGUAGE.get(path.suffix.lower())


def parse_language_filter(raw: str | None) -> tuple[LanguageId, ...]:
    if not raw or not raw.strip():
        return ("typescript", "tsx", "python", "swift", "kotlin")
    selected: list[LanguageId] = []
    for part in raw.split(","):
        key = part.strip().lower()
        if not key:
            continue
        mapped = SHORT_NAME_ALIASES.get(key)
        if mapped is None:
            valid = ", ".join(sorted(SHORT_NAME_ALIASES.keys()))
            raise ValueError(f"Unsupported language '{key}'. Choose from: {valid}")
        for lang_id in mapped:
            if lang_id not in selected:
                selected.append(lang_id)
    if not selected:
        raise ValueError("At least one language must be selected.")
    return tuple(selected)


@lru_cache(maxsize=8)
def get_language(lang_id: LanguageId) -> Language:
    if lang_id == "typescript":
        return Language(tree_sitter_typescript.language_typescript())
    if lang_id == "tsx":
        return Language(tree_sitter_typescript.language_tsx())
    if lang_id == "python":
        return Language(tree_sitter_python.language())
    if lang_id == "swift":
        return Language(tree_sitter_swift.language())
    if lang_id == "kotlin":
        return Language(tree_sitter_kotlin.language())
    raise ValueError(f"Unknown language: {lang_id}")


@lru_cache(maxsize=8)
def get_parser(lang_id: LanguageId) -> Parser:
    return Parser(get_language(lang_id))
