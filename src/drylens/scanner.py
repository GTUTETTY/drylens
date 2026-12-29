"""End-to-end repository scanner and cross-category Top-N refactor ranker."""

from __future__ import annotations

import time
from collections import Counter
from pathlib import Path

from drylens.clones import CandidateUnit, detect_clones, extract_candidate_units
from drylens.constants import RawLiteralHit, aggregate_constants, extract_literals
from drylens.languages import get_parser
from drylens.models import (
    CloneFinding,
    ConstantFinding,
    RefactorRecommendation,
    ScanOptions,
    ScanReport,
)
from drylens.walker import collect_source_files


def _clone_action(clone: CloneFinding) -> str:
    symbols = ", ".join(o.symbol for o in clone.occurrences[:3] if o.symbol)
    if clone.kind == "ui-component":
        if clone.language == "swift":
            return f"Extract shared SwiftUI View for {symbols} (parameterize differing props)."
        if clone.language == "kotlin":
            return f"Extract shared @Composable for {symbols} (parameterize differing props)."
        return f"Extract shared React/TSX component for {symbols} (parameterize differing props)."
    return f"Extract shared {clone.language} helper for {symbols} to remove duplicate logic."


def _constant_action(const: ConstantFinding) -> str:
    if const.kind == "color":
        return f"Move color '{const.value}' into a design token ({const.suggested_name})."
    if const.kind == "dimension":
        return f"Move size '{const.value}' into a layout constant ({const.suggested_name})."
    if const.kind == "url":
        return f"Centralize endpoint '{const.value}' into config ({const.suggested_name})."
    return f"Extract repeated literal '{const.value}' into constant ({const.suggested_name})."


def rank_refactors(
    clones: list[CloneFinding],
    constants: list[ConstantFinding],
    *,
    top: int,
) -> tuple[RefactorRecommendation, ...]:
    clone_items: list[tuple[float, RefactorRecommendation]] = []
    const_items: list[tuple[float, RefactorRecommendation]] = []

    for c in clones:
        names = " / ".join(o.symbol for o in c.occurrences[:2] if o.symbol)
        pct = int(c.similarity * 100)
        title = (
            f"Duplicate {c.language} {c.kind}: {names} "
            f"({c.match_type}, {pct}% match, ~{c.avg_lines} lines x {len(c.occurrences)})"
        )
        clone_items.append(
            (
                c.impact_score,
                RefactorRecommendation(
                    rank=0,
                    category=c.kind,
                    impact_score=c.impact_score,
                    title=title,
                    action=_clone_action(c),
                    languages=(c.language,),
                    file_count=c.file_count,
                    occurrence_count=len(c.occurrences),
                    estimated_lines_saved=c.estimated_lines_saved,
                    locations=c.occurrences,
                ),
            )
        )

    for k in constants:
        title = (
            f"Repeated {k.kind} '{k.value}' "
            f"({len(k.occurrences)}x across {k.file_count} file(s))"
        )
        const_items.append(
            (
                k.impact_score,
                RefactorRecommendation(
                    rank=0,
                    category="constant",
                    impact_score=k.impact_score,
                    title=title,
                    action=_constant_action(k),
                    languages=k.languages,
                    file_count=k.file_count,
                    occurrence_count=len(k.occurrences),
                    estimated_lines_saved=max(1, len(k.occurrences) - 1),
                    locations=k.occurrences,
                ),
            )
        )

    clone_items.sort(key=lambda pair: (-pair[0], -pair[1].file_count, pair[1].title))
    const_items.sort(key=lambda pair: (-pair[0], -pair[1].file_count, pair[1].title))

    limit = max(1, top)
    if clone_items and const_items and limit >= 2:
        # Balanced Top-N: reserve half the slots for structural clones so constants never hide them
        clone_quota = min(len(clone_items), max(1, (limit + 1) // 2))
        const_quota = min(len(const_items), limit - clone_quota)
        chosen = clone_items[:clone_quota] + const_items[:const_quota]
        if len(chosen) < limit:
            rest = clone_items[clone_quota:] + const_items[const_quota:]
            rest.sort(key=lambda pair: (-pair[0], -pair[1].file_count, pair[1].title))
            chosen.extend(rest[: limit - len(chosen)])
    else:
        chosen = (clone_items + const_items)[:limit]

    chosen.sort(key=lambda pair: (-pair[0], -pair[1].file_count, pair[1].title))
    ranked: list[RefactorRecommendation] = []
    for idx, (_, rec) in enumerate(chosen, start=1):
        ranked.append(
            RefactorRecommendation(
                rank=idx,
                category=rec.category,
                impact_score=rec.impact_score,
                title=rec.title,
                action=rec.action,
                languages=rec.languages,
                file_count=rec.file_count,
                occurrence_count=rec.occurrence_count,
                estimated_lines_saved=rec.estimated_lines_saved,
                locations=rec.locations,
            )
        )
    return tuple(ranked)


def scan_directory(root: str | Path, options: ScanOptions | None = None) -> ScanReport:
    opts = options or ScanOptions()
    root_path = Path(root).resolve()
    if not root_path.exists():
        raise FileNotFoundError(f"Path does not exist: {root_path}")

    t0 = time.perf_counter()
    files = collect_source_files(
        root_path,
        allowed_languages=frozenset(opts.languages),
        include_tests=opts.include_tests,
        max_files=opts.max_files,
        max_file_bytes=opts.max_file_bytes,
    )

    lang_counts: Counter[str] = Counter()
    literal_hits: list[RawLiteralHit] = []
    clone_units: list[CandidateUnit] = []

    for abs_path, rel_path, lang_id in files:
        try:
            source_bytes = abs_path.read_bytes()
        except OSError:
            continue
        parser = get_parser(lang_id)
        tree = parser.parse(source_bytes)
        lang_counts[lang_id] += 1

        literal_hits.extend(
            extract_literals(tree.root_node, rel_path=rel_path, lang_id=lang_id)
        )
        clone_units.extend(
            extract_candidate_units(
                tree.root_node,
                rel_path=rel_path,
                lang_id=lang_id,
                min_lines=opts.min_clone_lines,
                min_nodes=opts.min_clone_nodes,
            )
        )

    constants = aggregate_constants(
        literal_hits,
        min_occurrences=opts.min_constant_occurrences,
    )
    clones = detect_clones(
        clone_units,
        near_threshold=opts.near_clone_threshold,
    )
    top_refactors = rank_refactors(clones, constants, top=opts.top)
    max_score = top_refactors[0].impact_score if top_refactors else 0.0
    duration_ms = (time.perf_counter() - t0) * 1000.0

    return ScanReport(
        root=str(root_path),
        files_scanned=sum(lang_counts.values()),
        files_by_language=dict(sorted(lang_counts.items())),
        duration_ms=duration_ms,
        top_refactors=top_refactors,
        constants=tuple(constants),
        clones=tuple(clones),
        max_impact_score=max_score,
    )
