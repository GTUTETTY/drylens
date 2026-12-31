"""Structural AST clone detector for functions and UI components across 5 grammars."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass

from tree_sitter import Node

from drylens.languages import SPECS
from drylens.models import CloneFinding, CloneKind, CloneMatchType, LanguageId, Occurrence

JSX_MARKERS: frozenset[str] = frozenset(
    {"jsx_element", "jsx_self_closing_element", "jsx_fragment"}
)

# Meaningful unnamed operator/logical tokens preserved in both exact and normalized AST
# representations so edits like `<` -> `<=` or `&&` -> `||` are always detected as drift.
SIGNIFICANT_OPERATOR_TOKENS: frozenset[str] = frozenset(
    {
        "<",
        "<=",
        ">",
        ">=",
        "==",
        "!=",
        "===",
        "!==",
        "+",
        "-",
        "*",
        "/",
        "//",
        "%",
        "**",
        "+=",
        "-=",
        "*=",
        "/=",
        "%=",
        "&&",
        "||",
        "!",
        "??",
        "?.",
        "&",
        "|",
        "^",
        "~",
        "<<",
        ">>",
        ">>>",
        "..",
        "...",
        "..<",
        "and",
        "or",
        "not",
        "in",
        "is",
        "not in",
        "is not",
        "return",
        "throw",
        "raise",
        "break",
        "continue",
        "await",
        "yield",
    }
)


@dataclass(frozen=True)
class CandidateUnit:
    language: LanguageId
    kind: CloneKind
    file: str
    symbol: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    line_count: int
    node_count: int
    exact_hash: str
    normalized_hash: str
    shingles: frozenset[str]


def _node_text(node: Node) -> str:
    return node.text.decode("utf-8", errors="replace") if node.text else ""


def _contains_node_type(node: Node, targets: frozenset[str]) -> bool:
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur.type in targets:
            return True
        stack.extend(cur.named_children)
    return False


def _extract_symbol_name(node: Node, lang_id: LanguageId) -> str:
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return _node_text(name_node).strip()

    if lang_id in ("typescript", "tsx") and node.type == "arrow_function":
        parent = node.parent
        if parent is not None and parent.type == "variable_declarator":
            lhs = parent.child_by_field_name("name")
            if lhs is not None:
                return _node_text(lhs).strip()
        return "<anonymous>"

    for ch in node.named_children:
        if ch.type in ("identifier", "simple_identifier", "type_identifier", "property_identifier"):
            return _node_text(ch).strip()
    return "<anonymous>"


def _is_swift_view_struct(node: Node) -> bool:
    if node.type != "class_declaration":
        return False
    for ch in node.named_children:
        if ch.type == "inheritance_specifier" and "View" in _node_text(ch):
            return True
    txt = _node_text(node)
    return "var body: some View" in txt or "var body : some View" in txt


def _is_kotlin_composable(node: Node) -> bool:
    if node.type != "function_declaration":
        return False
    for ch in node.named_children:
        if ch.type == "modifiers" and "@Composable" in _node_text(ch):
            return True
    return False


def _canonicalize_ast(node: Node, lang_id: LanguageId) -> tuple[str, str, list[str], int]:
    """
    Return `(exact_repr, normalized_repr, token_stream, named_node_count)`.

    `normalized_repr` alpha-renames local variable identifiers to `$v0`, `$v1`, ...
    and literals to `$STR` / `$NUM` while preserving AST node types, UI element
    names, and property/modifier names.
    """
    spec = SPECS[lang_id]
    exact_parts: list[str] = []
    norm_parts: list[str] = []
    tokens: list[str] = []
    ident_map: dict[str, str] = {}
    node_count = 0

    def is_preserved_call_or_ui_ident(n: Node) -> bool:
        parent = n.parent
        if parent is None:
            return False
        pt = parent.type
        if pt in ("jsx_opening_element", "jsx_closing_element", "jsx_self_closing_element"):
            return parent.named_children[:1] == [n]
        if pt == "jsx_attribute":
            return parent.named_children[:1] == [n]
        if pt in ("call_expression", "call"):
            return parent.named_children[:1] == [n]
        if pt == "member_expression":
            return parent.child_by_field_name("property") == n
        if pt == "attribute":
            return parent.child_by_field_name("attribute") == n
        if pt == "navigation_suffix":
            return True
        if lang_id == "swift" and pt in ("navigation_expression", "user_type", "simple_identifier"):
            txt = _node_text(n)
            if txt[:1].isupper():
                return True
        if lang_id == "kotlin" and pt in ("call_expression", "user_type"):
            txt = _node_text(n)
            if txt[:1].isupper():
                return True
        return False

    def visit(n: Node, is_root: bool) -> None:
        nonlocal node_count
        ntype = n.type
        if ntype in spec.comment_nodes:
            return
        if not n.is_named:
            return

        node_count += 1
        # Skip the function/struct's own declaration name so renamed duplicates match!
        if not is_root and n.parent == node and ntype in (
            "identifier",
            "simple_identifier",
            "type_identifier",
            "property_identifier",
        ):
            exact_parts.append("(DECL_NAME)")
            norm_parts.append("(DECL_NAME)")
            return

        if ntype in spec.string_nodes:
            raw = _node_text(n)
            exact_parts.append(f"(STR:{raw})")
            norm_parts.append("(STR)")
            tokens.append("STR")
            return

        if ntype in spec.number_nodes:
            raw = _node_text(n)
            exact_parts.append(f"(NUM:{raw})")
            norm_parts.append("(NUM)")
            tokens.append("NUM")
            return

        if ntype in spec.identifier_nodes or ntype in (
            "property_identifier",
            "shorthand_property_identifier_pattern",
        ):
            raw = _node_text(n)
            exact_parts.append(f"(ID:{raw})")
            if is_preserved_call_or_ui_ident(n):
                norm_parts.append(f"(SYM:{raw})")
                tokens.append(f"SYM:{raw}")
            else:
                slot = ident_map.get(raw)
                if slot is None:
                    slot = f"$v{len(ident_map)}"
                    ident_map[raw] = slot
                norm_parts.append(f"(ID:{slot})")
                tokens.append(f"ID:{slot}")
            return

        exact_parts.append(f"({ntype}")
        norm_parts.append(f"({ntype}")
        tokens.append(ntype)
        for ch in n.children:
            if ch.is_named:
                visit(ch, False)
            else:
                op = _node_text(ch).strip()
                if op in SIGNIFICANT_OPERATOR_TOKENS:
                    exact_parts.append(f"(OP:{op})")
                    norm_parts.append(f"(OP:{op})")
                    tokens.append(f"OP:{op}")
        exact_parts.append(")")
        norm_parts.append(")")

    visit(node, True)
    return "".join(exact_parts), "".join(norm_parts), tokens, node_count


def _build_shingles(tokens: list[str], k: int = 4) -> frozenset[str]:
    if len(tokens) < k:
        return frozenset({"|".join(tokens)}) if tokens else frozenset()
    return frozenset("|".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1))


def extract_candidate_units(
    root: Node,
    *,
    rel_path: str,
    lang_id: LanguageId,
    min_lines: int = 6,
    min_nodes: int = 24,
) -> list[CandidateUnit]:
    spec = SPECS[lang_id]
    units: list[CandidateUnit] = []

    def walk(node: Node) -> None:
        kind: CloneKind | None = None
        if lang_id == "swift" and _is_swift_view_struct(node):
            kind = "ui-component"
        elif node.type in spec.function_nodes:
            is_ui = (lang_id == "tsx" and _contains_node_type(node, JSX_MARKERS)) or (
                lang_id == "kotlin" and _is_kotlin_composable(node)
            )
            kind = "ui-component" if is_ui else "function"

        if kind is not None:
            start_line = node.start_point.row + 1
            end_line = node.end_point.row + 1
            line_count = end_line - start_line + 1
            if line_count >= min_lines:
                exact_repr, norm_repr, tokens, node_count = _canonicalize_ast(node, lang_id)
                if node_count >= min_nodes:
                    symbol = _extract_symbol_name(node, lang_id)
                    units.append(
                        CandidateUnit(
                            language=lang_id,
                            kind=kind,
                            file=rel_path,
                            symbol=symbol,
                            start_line=start_line,
                            end_line=end_line,
                            start_byte=node.start_byte,
                            end_byte=node.end_byte,
                            line_count=line_count,
                            node_count=node_count,
                            exact_hash=hashlib.sha256(exact_repr.encode("utf-8")).hexdigest()[:12],
                            normalized_hash=hashlib.sha256(norm_repr.encode("utf-8")).hexdigest()[
                                :12
                            ],
                            shingles=_build_shingles(tokens),
                        )
                    )

        for ch in node.named_children:
            walk(ch)

    walk(root)
    return units


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    union = len(a | b)
    return inter / union


def _is_nested_inside(inner: CandidateUnit, outer: CandidateUnit) -> bool:
    return (
        inner.file == outer.file
        and outer.start_byte <= inner.start_byte
        and inner.end_byte <= outer.end_byte
        and (outer.start_byte < inner.start_byte or inner.end_byte < outer.end_byte)
    )


def detect_clones(
    units: list[CandidateUnit],
    *,
    near_threshold: float = 0.82,
) -> list[CloneFinding]:
    """Group Type-1 exact, Type-2 renamed, and Type-3 near AST clones with nested suppression."""
    # Phase 1: Exact normalized AST hash clusters (O(N))
    by_norm: dict[tuple[LanguageId, CloneKind, str], list[CandidateUnit]] = defaultdict(list)
    for u in units:
        by_norm[(u.language, u.kind, u.normalized_hash)].append(u)

    raw_clusters: list[tuple[list[CandidateUnit], CloneMatchType, float]] = []
    clustered_indices: set[int] = set()
    unit_to_idx = {id(u): idx for idx, u in enumerate(units)}

    for group in by_norm.values():
        if len(group) >= 2:
            exact_hashes = {u.exact_hash for u in group}
            match_type: CloneMatchType = "exact" if len(exact_hashes) == 1 else "renamed"
            raw_clusters.append((group, match_type, 1.0))
            for u in group:
                clustered_indices.add(unit_to_idx[id(u)])

    # Phase 2: Bounded Type-3 near-clone clustering for remaining units of same (lang, kind)
    unclustered_buckets: dict[tuple[LanguageId, CloneKind], list[CandidateUnit]] = defaultdict(list)
    for idx, u in enumerate(units):
        if idx not in clustered_indices:
            unclustered_buckets[(u.language, u.kind)].append(u)

    for bucket in unclustered_buckets.values():
        # Bound pairwise comparison to keep runtime fast on huge repos
        sorted_bucket = sorted(bucket, key=lambda u: u.node_count)
        visited: set[int] = set()
        n = len(sorted_bucket)
        for i in range(n):
            if i in visited:
                continue
            base = sorted_bucket[i]
            cluster = [base]
            sims: list[float] = []
            for j in range(i + 1, min(n, i + 45)):
                if j in visited:
                    continue
                other = sorted_bucket[j]
                if other.node_count > base.node_count * 1.35:
                    break
                if _is_nested_inside(base, other) or _is_nested_inside(other, base):
                    continue
                sim = _jaccard(base.shingles, other.shingles)
                if sim >= near_threshold:
                    cluster.append(other)
                    sims.append(sim)
                    visited.add(j)
            if len(cluster) >= 2:
                visited.add(i)
                avg_sim = round(sum(sims) / len(sims), 2)
                raw_clusters.append((cluster, "near", avg_sim))

    # Phase 3: Suppress nested sub-clones strictly enclosed by a larger clone cluster
    raw_clusters.sort(key=lambda item: -sum(u.line_count for u in item[0]))
    accepted: list[tuple[list[CandidateUnit], CloneMatchType, float]] = []
    for cand_group, mtype, sim in raw_clusters:
        is_subclone = False
        for parent_group, _, _ in accepted:
            if all(any(_is_nested_inside(cu, pu) for pu in parent_group) for cu in cand_group):
                is_subclone = True
                break
        if not is_subclone:
            accepted.append((cand_group, mtype, sim))

    # Build scored CloneFinding records
    findings: list[CloneFinding] = []
    for group, mtype, sim in accepted:
        ordered = sorted(group, key=lambda u: (u.file, u.start_line, u.end_line))
        first = ordered[0]
        files = {u.file for u in ordered}
        avg_lines = max(1, round(sum(u.line_count for u in ordered) / len(ordered)))
        lines_saved = avg_lines * (len(ordered) - 1)
        ui_boost = 1.4 if first.kind == "ui-component" else 1.0
        impact = round(lines_saved * (1.0 + 0.35 * (len(files) - 1)) * ui_boost * sim, 1)
        occs = tuple(
            Occurrence(
                file=u.file,
                start_line=u.start_line,
                end_line=u.end_line,
                symbol=u.symbol,
            )
            for u in ordered
        )
        findings.append(
            CloneFinding(
                fingerprint=first.normalized_hash,
                language=first.language,
                kind=first.kind,
                match_type=mtype,
                similarity=sim,
                avg_lines=avg_lines,
                estimated_lines_saved=lines_saved,
                file_count=len(files),
                impact_score=impact,
                occurrences=occs,
            )
        )

    findings.sort(key=lambda f: (-f.impact_score, -f.estimated_lines_saved, f.fingerprint))
    return findings
