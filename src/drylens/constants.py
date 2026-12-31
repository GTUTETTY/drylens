"""High-precision magic constant and design-token drift analyzer."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass

from tree_sitter import Node

from drylens.languages import SPECS
from drylens.models import ConstantFinding, ConstantKind, LanguageId, Occurrence

HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
KOTLIN_HEX_COLOR_RE = re.compile(r"^0[xX][0-9a-fA-F]{8}$")
CSS_COLOR_RE = re.compile(r"^(?:rgb|rgba|hsl|hsla)\([^)]+\)$", re.IGNORECASE)
URL_OR_API_RE = re.compile(r"^(?:https?://\S+|/(?:api|v\d+)/[A-Za-z0-9_./:-]+)$")
CSS_DIM_RE = re.compile(r"^\d+(?:\.\d+)?(?:px|rem|em|vh|vw)$")
SCREAMING_CONST_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
FORMAT_ONLY_RE = re.compile(r"^[\s{}\[\]():,./%sfd0-9_-]+$")
NON_ALNUM_RE = re.compile(r"[^A-Za-z0-9]+")

TRIVIAL_NUMBERS: frozenset[str] = frozenset(
    {
        "-1",
        "0",
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "8",
        "10",
        "60",
        "100",
        "180",
        "200",
        "255",
        "360",
        "1000",
        "0.0",
        "0.5",
        "1.0",
        "1.5",
        "2.0",
        "3.0",
        "4.0",
        "0f",
        "1f",
        "2f",
        "3f",
        "4f",
        "0.0f",
        "0.5f",
        "1.0f",
        "1.5f",
        "2.0f",
        "3.0f",
        "4.0f",
    }
)

TRIVIAL_STRINGS: frozenset[str] = frozenset(
    {
        "utf-8",
        "utf8",
        "ascii",
        "application/json",
        "text/plain",
        "text/html",
        "content-type",
        "authorization",
        "get",
        "post",
        "put",
        "patch",
        "delete",
        "head",
        "options",
        "true",
        "false",
        "null",
        "none",
        "undefined",
        "string",
        "number",
        "boolean",
        "object",
        "function",
        "error",
        "warning",
        "info",
        "debug",
        "status",
        "message",
        "result",
        "value",
        "index",
        "default",
        "unknown",
        "success",
        "failed",
        "pending",
        "active",
        "click",
        "change",
        "submit",
        "close",
        "open",
        "main",
        "localhost",
        "127.0.0.1",
        "title",
        "subtitle",
        "description",
        "label",
        "header",
        "footer",
        "content",
        "items",
        "count",
        "total",
        "width",
        "height",
        "color",
        "style",
        "props",
        "state",
        "event",
        "token",
        "handle",
        "query",
        "params",
        "headers",
        "payload",
        "response",
        "request",
        "config",
        "metadata",
        "version",
        "created",
        "updated",
        "enabled",
        "disabled",
        "action",
        "button",
        "cancel",
        "confirm",
        "continue",
        "email",
        "password",
        "use client",
        "use server",
        "use strict",
        "use cache",
    }
)

UI_DIMENSION_HINTS: frozenset[str] = frozenset(
    {
        "padding",
        "spacing",
        "cornerradius",
        "radius",
        "width",
        "height",
        "fontsize",
        "size",
        "margin",
        "gap",
        "offset",
        "dp",
        "sp",
        "borderwidth",
        "linewidth",
    }
)

LOG_CALL_HINTS: frozenset[str] = frozenset(
    {"log", "debug", "info", "warn", "warning", "error", "print", "println", "console"}
)

KIND_MULTIPLIER: dict[ConstantKind, float] = {
    "color": 1.85,
    "url": 1.65,
    "dimension": 1.50,
    "number": 1.15,
    "string": 1.00,
}


@dataclass(frozen=True)
class RawLiteralHit:
    normalized_value: str
    kind: ConstantKind
    language: LanguageId
    occurrence: Occurrence


def _node_text(node: Node) -> str:
    return node.text.decode("utf-8", errors="replace") if node.text else ""


def _unquote_string(raw: str) -> str | None:
    s = raw.strip()
    if len(s) < 2:
        return None
    # Strip Python string prefixes (r, u, b, f)
    idx = 0
    while idx < len(s) and s[idx] in "rRbBuUfF":
        if s[idx] in "fF":
            return None  # Ignore Python f-strings
        idx += 1
    s = s[idx:]
    for triple in ('"""', "'''"):
        if s.startswith(triple) and s.endswith(triple) and len(s) >= 6:
            return s[3:-3]
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'", "`"):
        return s[1:-1]
    return None


def _is_inside_const_definition(node: Node, lang_id: LanguageId) -> bool:
    """Skip literals already being assigned to a named ALL_CAPS constant."""
    cur = node.parent
    depth = 0
    while cur is not None and depth < 4:
        t = cur.type
        if lang_id in ("typescript", "tsx") and t == "variable_declarator":
            name_node = cur.child_by_field_name("name")
            if name_node is not None and SCREAMING_CONST_RE.match(_node_text(name_node)):
                return True
        elif lang_id == "python" and t == "assignment":
            left = cur.child_by_field_name("left")
            if left is not None and SCREAMING_CONST_RE.match(_node_text(left)):
                return True
        elif lang_id in ("swift", "kotlin") and t == "property_declaration":
            # Fast check on first 60 bytes only (never decode huge multiline bodies)
            head = (cur.text[:60].decode("utf-8", errors="replace") if cur.text else "")
            if "const val " in head or "static let " in head:
                return True
            for ch in cur.named_children:
                if ch.type in (
                    "pattern",
                    "variable_declaration",
                    "simple_identifier",
                    "identifier",
                ):
                    ident = _node_text(ch).split(":", 1)[0].strip()
                    if SCREAMING_CONST_RE.match(ident):
                        return True
        cur = cur.parent
        depth += 1
    return False


def _is_dict_or_object_key(node: Node) -> bool:
    parent = node.parent
    if parent is None:
        return False
    return parent.type == "pair" and parent.child_by_field_name("key") == node


def _is_inside_log_call(node: Node) -> bool:
    cur = node.parent
    depth = 0
    while cur is not None and depth < 5:
        if cur.type in ("call_expression", "call"):
            first = cur.named_children[0] if cur.named_children else None
            if first is not None and (first.end_byte - first.start_byte) <= 64:
                head = _node_text(first).lower()
                parts = re.split(r"[.\s(]+", head)
                if any(p in LOG_CALL_HINTS for p in parts[-2:]):
                    return True
        cur = cur.parent
        depth += 1
    return False


def _is_python_docstring(node: Node) -> bool:
    parent = node.parent
    if parent is None or parent.type != "expression_statement":
        return False
    gp = parent.parent
    if gp is None or gp.type not in ("module", "block"):
        return False
    return bool(gp.named_children and gp.named_children[0] == parent)


def _has_interpolated_descendant(node: Node, markers: frozenset[str]) -> bool:
    stack = list(node.children)
    while stack:
        cur = stack.pop()
        if cur.type in markers:
            return True
        stack.extend(cur.children)
    return False


def _is_ui_dimension_context(node: Node, lang_id: LanguageId) -> tuple[bool, str | None]:
    """Detect SwiftUI padding/spacing/cornerRadius or Kotlin .dp/.sp or TSX style dimensions."""
    parent = node.parent
    if parent is None:
        return False, None
    # Never classify binary math divisors like `width / 2f` or `height * 0.5` as layout tokens
    if parent.type in (
        "multiplicative_expression",
        "additive_expression",
        "binary_expression",
        "binary_operator",
    ):
        return False, None
    if lang_id == "kotlin" and parent.type == "navigation_expression":
        if (parent.end_byte - parent.start_byte) <= 24:
            nav_txt = _node_text(parent).strip()
            if nav_txt.endswith(".dp") or nav_txt.endswith(".sp"):
                return True, nav_txt
        return False, None
    # Check immediate named argument label or callee tail (fast, never decodes huge bodies)
    cur: Node | None = parent
    depth = 0
    while cur is not None and depth < 4:
        if cur.type in ("value_argument", "pair") and (cur.end_byte - cur.start_byte) <= 80:
            snippet = _node_text(cur).lower()
            if any(hint in snippet for hint in UI_DIMENSION_HINTS):
                return True, None
        elif cur.type in ("call_expression", "call") and cur.named_children:
            callee = cur.named_children[0]
            tail = (
                callee.text[-40:].decode("utf-8", errors="replace").lower()
                if callee.text
                else ""
            )
            if any(hint in tail for hint in UI_DIMENSION_HINTS):
                return True, None
        cur = cur.parent
        depth += 1
    return False, None


def _is_export_source_string(node: Node) -> bool:
    parent = node.parent
    if parent is None:
        return False
    if parent.type == "export_statement":
        src = parent.child_by_field_name("source")
        return src == node
    return False


def _classify_string(value: str) -> ConstantKind | None:
    stripped = value.strip()
    if not stripped:
        return None
    if HEX_COLOR_RE.match(stripped) or CSS_COLOR_RE.match(stripped):
        return "color"
    if URL_OR_API_RE.match(stripped):
        return "url"
    if CSS_DIM_RE.match(stripped):
        return "dimension"
    if len(stripped) < 5 or len(stripped) > 80:
        return None
    if stripped.lower() in TRIVIAL_STRINGS:
        return None
    if FORMAT_ONLY_RE.match(stripped):
        return None
    if "\n" in stripped:
        return None
    # Keep concise tokens/keys/messages; skip long prose sentences (> 5 words).
    if len(stripped.split()) > 5:
        return None
    # Skip relative file paths like "./foo" or "../bar"
    if stripped.startswith("./") or stripped.startswith("../"):
        return None
    return "string"


def _classify_number(raw: str, node: Node, lang_id: LanguageId) -> tuple[ConstantKind, str] | None:
    cleaned = raw.strip().replace("_", "")
    if KOTLIN_HEX_COLOR_RE.match(cleaned):
        return "color", cleaned.upper()
    if cleaned.lower().startswith("0x") and len(cleaned) == 8:
        return "color", "#" + cleaned[2:].upper()
    is_dim, dim_override = _is_ui_dimension_context(node, lang_id)
    if is_dim:
        label = dim_override if dim_override else cleaned
        # Without an explicit unit (.dp/.sp), still ignore trivial math bases (0, 1, 2, 2f, etc.)
        if dim_override is None and cleaned.lower() in TRIVIAL_NUMBERS:
            return None
        if cleaned in ("0", "0.0", "1", "1.0", "0f", "1f"):
            return None
        return "dimension", label
    if cleaned.lower() in TRIVIAL_NUMBERS:
        return None
    # Skip small single-digit ints outside UI dimension context (loop indices, array slices, etc.)
    try:
        num_val = float(cleaned.rstrip("fFlLuU"))
        if abs(num_val) < 10 and num_val.is_integer():
            return None
    except ValueError:
        return None
    return "number", cleaned


def _suggest_constant_name(value: str, kind: ConstantKind) -> str:
    prefix = {
        "color": "COLOR",
        "url": "ENDPOINT",
        "dimension": "SPACING",
        "number": "THRESHOLD",
        "string": "TOKEN",
    }[kind]
    slug = NON_ALNUM_RE.sub("_", value).strip("_").upper()
    if not slug:
        slug = "VALUE"
    if len(slug) > 24:
        slug = slug[:24].rstrip("_")
    return f"{prefix}_{slug}"


def extract_literals(
    root: Node,
    *,
    rel_path: str,
    lang_id: LanguageId,
) -> list[RawLiteralHit]:
    """Walk one parsed AST and return filtered high-signal literal occurrences."""
    spec = SPECS[lang_id]
    hits: list[RawLiteralHit] = []

    def walk(node: Node, ignored: bool) -> None:
        ntype = node.type
        if ntype in spec.comment_nodes:
            return
        if ntype in spec.ignored_ancestor_nodes and ntype != "export_statement":
            return
        if ignored:
            return

        if ntype in spec.string_nodes:
            if _is_export_source_string(node) or _is_dict_or_object_key(node):
                return
            if lang_id == "python" and _is_python_docstring(node):
                return
            if _has_interpolated_descendant(node, spec.interpolated_child_nodes):
                return
            raw = _node_text(node)
            if lang_id == "kotlin" and "$" in raw:
                return
            if _is_inside_const_definition(node, lang_id) or _is_inside_log_call(node):
                return
            unquoted = _unquote_string(raw)
            if unquoted is None:
                return
            kind = _classify_string(unquoted)
            if kind is None:
                return
            norm_val = unquoted.strip().upper() if kind == "color" else unquoted.strip()
            hits.append(
                RawLiteralHit(
                    normalized_value=norm_val,
                    kind=kind,
                    language=lang_id,
                    occurrence=Occurrence(
                        file=rel_path,
                        start_line=node.start_point.row + 1,
                        end_line=node.end_point.row + 1,
                    ),
                )
            )
            return

        if ntype in spec.number_nodes:
            if _is_inside_const_definition(node, lang_id) or _is_inside_log_call(node):
                return
            raw = _node_text(node)
            classified = _classify_number(raw, node, lang_id)
            if classified is None:
                return
            kind, norm_val = classified
            hits.append(
                RawLiteralHit(
                    normalized_value=norm_val,
                    kind=kind,
                    language=lang_id,
                    occurrence=Occurrence(
                        file=rel_path,
                        start_line=node.start_point.row + 1,
                        end_line=node.end_point.row + 1,
                    ),
                )
            )
            return

        for child in node.children:
            walk(child, ignored)

    walk(root, False)
    return hits


def aggregate_constants(
    hits: list[RawLiteralHit],
    *,
    min_occurrences: int = 3,
) -> list[ConstantFinding]:
    grouped: dict[tuple[ConstantKind, str], list[RawLiteralHit]] = defaultdict(list)
    for hit in hits:
        grouped[(hit.kind, hit.normalized_value)].append(hit)

    findings: list[ConstantFinding] = []
    for (kind, value), items in grouped.items():
        if len(items) < min_occurrences:
            continue
        files = {i.occurrence.file for i in items}
        # Require cross-file spread (>=2 files) OR heavier repetition (>=4 in a single file)
        if len(files) < 2 and len(items) < max(4, min_occurrences + 1):
            continue
        langs = tuple(sorted({i.language for i in items}))
        occs = tuple(
            sorted(
                (i.occurrence for i in items),
                key=lambda o: (o.file, o.start_line, o.end_line),
            )
        )
        mult = KIND_MULTIPLIER[kind]
        # Logarithmic scaling keeps constant drift calibrated against multi-line structural clones
        impact = round(math.log2(len(occs) + 1) * math.log2(len(files) + 1) * mult * 3.5, 1)
        findings.append(
            ConstantFinding(
                value=value,
                kind=kind,
                suggested_name=_suggest_constant_name(value, kind),
                languages=langs,
                occurrences=occs,
                file_count=len(files),
                impact_score=impact,
            )
        )

    findings.sort(key=lambda f: (-f.impact_score, -len(f.occurrences), f.value))
    return findings
