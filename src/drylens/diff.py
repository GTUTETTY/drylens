"""Pull-request diff analysis: Clone Drift (fix-propagation warnings) and new duplication."""

from __future__ import annotations

import difflib
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from drylens import __version__
from drylens.clones import CandidateUnit, _jaccard, detect_clones, extract_candidate_units
from drylens.constants import RawLiteralHit, aggregate_constants, extract_literals
from drylens.git_snapshot import (
    SnapshotFile,
    compute_changed_paths,
    compute_renamed_paths,
    load_git_ref_files,
    load_worktree_files,
    resolve_git_context,
    validate_git_ref,
)
from drylens.languages import get_parser
from drylens.models import CloneFinding, CloneKind, ConstantFinding, ScanOptions

DriftSeverity = Literal["high", "medium"]
NewCloneStatus = Literal["new", "expanded"]
NewConstantStatus = Literal["new", "grown"]


def _sarif_uri(path: str) -> str:
    return quote(path.replace("\\", "/"), safe="/-._~")


@dataclass(frozen=True)
class CloneDriftMember:
    file: str
    symbol: str
    start_line: int
    end_line: int
    changed: bool
    structural_change: bool
    added_lines: tuple[str, ...] = ()
    removed_lines: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "file": self.file,
            "symbol": self.symbol,
            "startLine": self.start_line,
            "endLine": self.end_line,
            "changed": self.changed,
            "structuralChange": self.structural_change,
        }
        if self.added_lines:
            out["addedLines"] = list(self.added_lines)
        if self.removed_lines:
            out["removedLines"] = list(self.removed_lines)
        return out


@dataclass(frozen=True)
class CloneDriftWarning:
    fingerprint: str
    language: str
    kind: CloneKind
    base_similarity: float
    severity: DriftSeverity
    summary: str
    changed_members: tuple[CloneDriftMember, ...]
    unchanged_members: tuple[CloneDriftMember, ...]
    suggested_action: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "language": self.language,
            "kind": self.kind,
            "baseSimilarity": self.base_similarity,
            "severity": self.severity,
            "summary": self.summary,
            "changedCount": len(self.changed_members),
            "totalCloneMembers": len(self.changed_members) + len(self.unchanged_members),
            "changedMembers": [m.to_dict() for m in self.changed_members],
            "unchangedMembers": [m.to_dict() for m in self.unchanged_members],
            "suggestedAction": self.suggested_action,
        }


@dataclass(frozen=True)
class NewCloneFinding:
    status: NewCloneStatus
    clone: CloneFinding
    touched_files: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "touchedFiles": list(self.touched_files),
            "clone": self.clone.to_dict(),
        }


@dataclass(frozen=True)
class NewConstantFinding:
    status: NewConstantStatus
    constant: ConstantFinding
    base_occurrences: int
    head_occurrences: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "baseOccurrences": self.base_occurrences,
            "headOccurrences": self.head_occurrences,
            "constant": self.constant.to_dict(),
        }


@dataclass(frozen=True)
class DiffReport:
    root: str
    base_ref: str
    head_ref: str
    files_changed: int
    existing_clone_groups: int
    new_clones: tuple[NewCloneFinding, ...]
    clone_drifts: tuple[CloneDriftWarning, ...]
    new_constants: tuple[NewConstantFinding, ...]
    duration_ms: float

    @property
    def high_drift_count(self) -> int:
        return sum(1 for d in self.clone_drifts if d.severity == "high")

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": "drylens",
            "version": __version__,
            "mode": "diff",
            "root": self.root,
            "baseRef": self.base_ref,
            "headRef": self.head_ref,
            "filesChanged": self.files_changed,
            "durationMs": round(self.duration_ms, 2),
            "existingCloneGroups": self.existing_clone_groups,
            "newCloneGroups": len(self.new_clones),
            "cloneDriftWarnings": len(self.clone_drifts),
            "highSeverityDrifts": self.high_drift_count,
            "newConstantsCount": len(self.new_constants),
            "cloneDrifts": [d.to_dict() for d in self.clone_drifts],
            "newClones": [c.to_dict() for c in self.new_clones],
            "newConstants": [k.to_dict() for k in self.new_constants[:15]],
        }

    def to_text(self) -> str:
        lines = [
            f"DryLens v{__version__} - Pull Request Analysis ({self.base_ref}..{self.head_ref})",
            f"Changed files: {self.files_changed} | Analyzed in {self.duration_ms:.1f}ms",
            "",
            f"Existing duplication groups : {self.existing_clone_groups}",
            f"New/expanded clone groups   : {len(self.new_clones)}",
            f"Clone drift warnings        : {len(self.clone_drifts)} "
            f"({self.high_drift_count} high)",
            f"New/grown magic constants   : {len(self.new_constants)}",
        ]

        if self.clone_drifts:
            lines.append("")
            lines.append("FIX PROPAGATION / CLONE DRIFT WARNINGS")
            lines.append("-" * 68)
            for drift in self.clone_drifts:
                pct = int(round(drift.base_similarity * 100))
                lines.append(
                    f"[{drift.severity.upper()}] {drift.summary} "
                    f"(base {pct}% {drift.language} {drift.kind} match)"
                )
                for m in drift.changed_members:
                    lines.append(f"  Changed: {m.file}:{m.start_line}-{m.end_line} ({m.symbol})")
                    for rem in m.removed_lines[:4]:
                        lines.append(f"    - {rem}")
                    for add in m.added_lines[:4]:
                        lines.append(f"    + {add}")
                lines.append("  Potentially stale sibling clones:")
                for u in drift.unchanged_members[:5]:
                    lines.append(f"    * {u.file}:{u.start_line}-{u.end_line} ({u.symbol})")
                if len(drift.unchanged_members) > 5:
                    lines.append(f"    * ... and {len(drift.unchanged_members) - 5} more")
                lines.append(f"  Suggested action: {drift.suggested_action}")
                lines.append("")

        if self.new_clones:
            lines.append("")
            lines.append("NEW / EXPANDED DUPLICATION INTRODUCED IN THIS DIFF")
            lines.append("-" * 68)
            for item in self.new_clones[:10]:
                c = item.clone
                pct = int(round(c.similarity * 100))
                tag = "NEW CLONE" if item.status == "new" else "EXPANDED CLONE"
                lines.append(
                    f"[{tag}] {c.language} {c.kind} ({c.match_type}, {pct}% match, "
                    f"~{c.avg_lines} lines x {len(c.occurrences)}, score={c.impact_score:.1f})"
                )
                for occ in c.occurrences[:4]:
                    sym = f" ({occ.symbol})" if occ.symbol else ""
                    lines.append(f"  - {occ.file}:{occ.start_line}-{occ.end_line}{sym}")
                lines.append("")

        if self.new_constants:
            lines.append("")
            lines.append("NEW / GROWN MAGIC CONSTANTS IN TOUCHED FILES")
            lines.append("-" * 68)
            for kc in self.new_constants[:8]:
                const = kc.constant
                delta = f"{kc.base_occurrences} -> {kc.head_occurrences}"
                lines.append(
                    f"[{kc.status.upper()}] {const.kind} '{const.value}' ({delta} occurrences) "
                    f"-> suggest {const.suggested_name}"
                )

        if not self.clone_drifts and not self.new_clones and not self.new_constants:
            lines.append("")
            lines.append("Clean diff: no clone drift or new structural duplication detected.")

        return "\n".join(lines)

    def to_markdown(self) -> str:
        """Render concise GitHub Actions Job Summary / PR comment markdown."""
        lines = [
            f"### DryLens Pull Request Radar (`{self.base_ref}` -> `{self.head_ref}`)",
            "",
            f"- Existing clone groups: **{self.existing_clone_groups}**",
            f"- New / expanded clone groups: **{len(self.new_clones)}**",
            f"- Clone drift warnings: **{len(self.clone_drifts)}** "
            f"({self.high_drift_count} high)",
            f"- New / grown constants: **{len(self.new_constants)}**",
            "",
        ]
        if self.clone_drifts:
            lines.append("#### Clone Drift / Fix-Propagation Warnings")
            lines.append("")
            for d in self.clone_drifts:
                pct = int(round(d.base_similarity * 100))
                lines.append(
                    f"- **{d.severity.upper()}** — {d.summary} "
                    f"(`{d.language}` {d.kind}, {pct}% base similarity)"
                )
                for m in d.changed_members:
                    lines.append(
                        f"  - Changed: `{m.file}:{m.start_line}-{m.end_line}` (`{m.symbol}`)"
                    )
                    if m.added_lines or m.removed_lines:
                        lines.append("  ```diff")
                        for rem in m.removed_lines[:4]:
                            lines.append(f"  - {rem}")
                        for add in m.added_lines[:4]:
                            lines.append(f"  + {add}")
                        lines.append("  ```")
                stale_list = ", ".join(
                    f"`{u.file}:{u.start_line}` (`{u.symbol}`)" for u in d.unchanged_members[:5]
                )
                lines.append(f"  - Potentially stale siblings: {stale_list}")
                lines.append(f"  - Action: {d.suggested_action}")
                lines.append("")

        if self.new_clones:
            lines.append("#### New or Expanded Duplication")
            lines.append("")
            for item in self.new_clones[:10]:
                c = item.clone
                locs = ", ".join(f"`{o.file}:{o.start_line}`" for o in c.occurrences[:4])
                lines.append(
                    f"- **{item.status.upper()}** `{c.language}` {c.kind} "
                    f"(~{c.avg_lines} lines x {len(c.occurrences)}, "
                    f"{int(round(c.similarity * 100))}% match): {locs}"
                )
            lines.append("")

        if not self.clone_drifts and not self.new_clones:
            lines.append("No clone drift or new structural duplication detected in this diff.")

        return "\n".join(lines)

    def to_sarif(self) -> dict[str, Any]:
        """Render SARIF 2.1.0 report suitable for GitHub Code Scanning."""
        rules = [
            {
                "id": "drylens/clone-drift",
                "name": "CloneDriftFixPropagation",
                "shortDescription": {
                    "text": "Structural clone changed in one copy while sibling clones stayed stale"
                },
                "defaultConfiguration": {"level": "warning"},
            },
            {
                "id": "drylens/new-clone",
                "name": "NewStructuralClone",
                "shortDescription": {
                    "text": "Pull request introduced or expanded a structural AST clone"
                },
                "defaultConfiguration": {"level": "note"},
            },
            {
                "id": "drylens/new-constant",
                "name": "NewMagicConstant",
                "shortDescription": {
                    "text": "Pull request introduced or grew repeated magic literal / design token"
                },
                "defaultConfiguration": {"level": "note"},
            },
        ]

        results: list[dict[str, Any]] = []
        for drift in self.clone_drifts:
            primary = drift.changed_members[0]
            related = [
                {
                    "id": idx,
                    "physicalLocation": {
                        "artifactLocation": {"uri": _sarif_uri(u.file)},
                        "region": {"startLine": u.start_line, "endLine": u.end_line},
                    },
                    "message": {
                        "text": f"Untouched sibling clone '{u.symbol}' ({u.file}:{u.start_line})"
                    },
                }
                for idx, u in enumerate(drift.unchanged_members, start=1)
            ]
            results.append(
                {
                    "ruleId": "drylens/clone-drift",
                    "ruleIndex": 0,
                    "level": "warning" if drift.severity == "high" else "note",
                    "message": {"text": f"{drift.summary}. {drift.suggested_action}"},
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": _sarif_uri(primary.file)},
                                "region": {
                                    "startLine": primary.start_line,
                                    "endLine": primary.end_line,
                                },
                            }
                        }
                    ],
                    "relatedLocations": related,
                }
            )

        for item in self.new_clones:
            first = item.clone.occurrences[0]
            results.append(
                {
                    "ruleId": "drylens/new-clone",
                    "ruleIndex": 1,
                    "level": "warning" if item.clone.impact_score >= 30 else "note",
                    "message": {
                        "text": (
                            f"{item.status.title()} {item.clone.language} {item.clone.kind} clone "
                            f"(~{item.clone.avg_lines} lines x {len(item.clone.occurrences)}, "
                            f"{int(round(item.clone.similarity * 100))}% match)."
                        )
                    },
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": _sarif_uri(first.file)},
                                "region": {
                                    "startLine": first.start_line,
                                    "endLine": first.end_line,
                                },
                            }
                        }
                    ],
                }
            )

        for kc in self.new_constants[:15]:
            first_occ = kc.constant.occurrences[0]
            results.append(
                {
                    "ruleId": "drylens/new-constant",
                    "ruleIndex": 2,
                    "level": "note",
                    "message": {
                        "text": (
                            f"{kc.status.title()} repeated {kc.constant.kind} "
                            f"'{kc.constant.value}' ({kc.base_occurrences} -> "
                            f"{kc.head_occurrences} occurrences; suggest "
                            f"{kc.constant.suggested_name})."
                        )
                    },
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": _sarif_uri(first_occ.file)},
                                "region": {
                                    "startLine": first_occ.start_line,
                                    "endLine": first_occ.end_line,
                                },
                            }
                        }
                    ],
                }
            )

        return {
            "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "version": "2.1.0",
            "runs": [
                {
                    "tool": {
                        "driver": {
                            "name": "DryLens",
                            "version": __version__,
                            "informationUri": "https://github.com/GTUTETTY/drylens",
                            "rules": rules,
                        }
                    },
                    "results": results,
                }
            ],
        }


def _normalize_eol(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n")


def _parse_snapshot_file(
    sf: SnapshotFile,
    opts: ScanOptions,
) -> tuple[list[CandidateUnit], list[RawLiteralHit]]:
    parser = get_parser(sf.lang_id)
    tree = parser.parse(sf.content)
    literals = extract_literals(tree.root_node, rel_path=sf.rel_path, lang_id=sf.lang_id)
    units = extract_candidate_units(
        tree.root_node,
        rel_path=sf.rel_path,
        lang_id=sf.lang_id,
        min_lines=opts.min_clone_lines,
        min_nodes=opts.min_clone_nodes,
    )
    return units, literals


def _extract_snippet_diff(
    base_bytes: bytes | None,
    base_unit: CandidateUnit,
    head_bytes: bytes | None,
    head_unit: CandidateUnit,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if base_bytes is None or head_bytes is None:
        return (), ()
    base_lines = base_bytes.decode("utf-8", errors="replace").splitlines()
    head_lines = head_bytes.decode("utf-8", errors="replace").splitlines()
    b_slice = base_lines[max(0, base_unit.start_line - 1) : base_unit.end_line]
    h_slice = head_lines[max(0, head_unit.start_line - 1) : head_unit.end_line]

    added: list[str] = []
    removed: list[str] = []
    matcher = difflib.SequenceMatcher(None, b_slice, h_slice)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            for line in b_slice[i1:i2]:
                stripped = line.strip()
                if stripped and not stripped.startswith(("//", "#", "/*", "*")):
                    removed.append(stripped)
        if tag in ("replace", "insert"):
            for line in h_slice[j1:j2]:
                stripped = line.strip()
                if stripped and not stripped.startswith(("//", "#", "/*", "*")):
                    added.append(stripped)
    return tuple(added[:6]), tuple(removed[:6])


def _unit_key(
    file: str, start_line: int, end_line: int, symbol: str | None
) -> tuple[str, int, int, str]:
    return (file, start_line, end_line, symbol or "<anonymous>")


def _infer_content_renames(
    base_files: dict[str, SnapshotFile],
    head_files: dict[str, SnapshotFile],
    existing_renames: dict[str, str],
) -> dict[str, str]:
    """Supplement git renames with normalized-content matching for untracked/worktree renames."""
    renames = dict(existing_renames)
    claimed_new = set(renames.values())
    deleted = [p for p in sorted(base_files) if p not in head_files and p not in renames]
    added = [p for p in sorted(head_files) if p not in base_files and p not in claimed_new]
    if not deleted or not added:
        return renames

    added_by_content: dict[tuple[str, bytes], list[str]] = {}
    for ap in added:
        hf = head_files[ap]
        added_by_content.setdefault((hf.lang_id, _normalize_eol(hf.content)), []).append(ap)

    for dp in deleted:
        bf = base_files[dp]
        candidates = added_by_content.get((bf.lang_id, _normalize_eol(bf.content)))
        if candidates:
            target = candidates.pop(0)
            renames[dp] = target
            claimed_new.add(target)
    return renames


def _match_units_one_to_one(
    base_units_group: list[CandidateUnit],
    head_units_by_file: dict[str, list[CandidateUnit]],
    file_renames: dict[str, str],
) -> dict[tuple[str, int, int, str], CandidateUnit]:
    """
    One-to-one matching from base clone units to head units across files (including renames).

    Pass 1 matches exact symbol names (preferring exact hash match, then nearest line).
    Pass 2 matches remaining units by structural Jaccard similarity (>= 0.55) against
    only UNCLAIMED head units so a deleted unit never aliases an already-matched sibling.
    """
    matched: dict[tuple[str, int, int, str], CandidateUnit] = {}
    claimed_head: set[tuple[str, int, int, str]] = set()
    unmatched: list[CandidateUnit] = []

    # Pass 1: exact symbol matches in target file (accounting for renames)
    for bu in base_units_group:
        target_file = file_renames.get(bu.file, bu.file)
        candidates = [
            hu
            for hu in head_units_by_file.get(target_file, [])
            if hu.kind == bu.kind
            and hu.symbol == bu.symbol
            and _unit_key(hu.file, hu.start_line, hu.end_line, hu.symbol) not in claimed_head
        ]
        if candidates:
            chosen = min(
                candidates,
                key=lambda hu: (
                    0 if hu.exact_hash == bu.exact_hash else 1,
                    abs(hu.start_line - bu.start_line),
                ),
            )
            matched[_unit_key(bu.file, bu.start_line, bu.end_line, bu.symbol)] = chosen
            claimed_head.add(
                _unit_key(chosen.file, chosen.start_line, chosen.end_line, chosen.symbol)
            )
        else:
            unmatched.append(bu)

    # Pass 2: structural fallback ONLY against unclaimed head units in the same target file
    for bu in unmatched:
        target_file = file_renames.get(bu.file, bu.file)
        candidates = [
            hu
            for hu in head_units_by_file.get(target_file, [])
            if hu.kind == bu.kind
            and _unit_key(hu.file, hu.start_line, hu.end_line, hu.symbol) not in claimed_head
        ]
        best_unit: CandidateUnit | None = None
        best_score = 0.0
        for hu in candidates:
            sim = _jaccard(bu.shingles, hu.shingles)
            if sim > best_score:
                best_score = sim
                best_unit = hu
        if best_unit is not None and best_score >= 0.55:
            matched[_unit_key(bu.file, bu.start_line, bu.end_line, bu.symbol)] = best_unit
            claimed_head.add(
                _unit_key(
                    best_unit.file,
                    best_unit.start_line,
                    best_unit.end_line,
                    best_unit.symbol,
                )
            )

    return matched


def diff_git_refs(
    root: str | Path,
    *,
    base: str = "HEAD~1",
    head: str | None = None,
    options: ScanOptions | None = None,
) -> DiffReport:
    """
    Compare AST clones and magic constants between `base` git ref and `head`
    (a git ref or `None` / `"WORKTREE"` for the current working directory).
    """
    opts = options or ScanOptions()
    target = Path(root).resolve()
    t0 = time.perf_counter()

    git_root, subpath = resolve_git_context(target)
    base_sha = validate_git_ref(git_root, base)
    if head is None or head.upper() == "WORKTREE":
        use_worktree = True
        head_sha: str | None = None
        head_label = "WORKTREE"
    else:
        use_worktree = False
        head_sha = validate_git_ref(git_root, head)
        head_label = head

    allowed = frozenset(opts.languages)
    base_files = load_git_ref_files(
        git_root,
        subpath,
        base_sha,
        allowed_languages=allowed,
        include_tests=opts.include_tests,
        max_files=opts.max_files,
        max_file_bytes=opts.max_file_bytes,
    )
    if use_worktree:
        head_files = load_worktree_files(
            target,
            allowed_languages=allowed,
            include_tests=opts.include_tests,
            max_files=opts.max_files,
            max_file_bytes=opts.max_file_bytes,
        )
    else:
        assert head_sha is not None
        head_files = load_git_ref_files(
            git_root,
            subpath,
            head_sha,
            allowed_languages=allowed,
            include_tests=opts.include_tests,
            max_files=opts.max_files,
            max_file_bytes=opts.max_file_bytes,
        )

    git_changed = compute_changed_paths(git_root, subpath, base_sha, head_sha)
    try:
        git_renames = compute_renamed_paths(git_root, subpath, base_sha, head_sha)
    except Exception:
        git_renames = {}
    file_renames = _infer_content_renames(base_files, head_files, git_renames)

    # Track real changes while avoiding CRLF false positives and max_files truncation artifacts
    truncated = len(base_files) >= opts.max_files or len(head_files) >= opts.max_files
    changed_paths: set[str] = set(git_changed)
    for rel in set(base_files) & set(head_files):
        if _normalize_eol(base_files[rel].content) != _normalize_eol(head_files[rel].content):
            changed_paths.add(rel)
    if not truncated:
        for rel in set(base_files) ^ set(head_files):
            changed_paths.add(rel)
    for old_rel, new_rel in file_renames.items():
        changed_paths.add(old_rel)
        changed_paths.add(new_rel)

    # Parse snapshots while reusing AST parse results for normalized-equal files
    parsed_cache: dict[str, tuple[list[CandidateUnit], list[RawLiteralHit]]] = {}
    base_units: list[CandidateUnit] = []
    base_literals: list[RawLiteralHit] = []
    head_units: list[CandidateUnit] = []
    head_literals: list[RawLiteralHit] = []

    for rel, bf in base_files.items():
        hf = head_files.get(rel)
        u_list, l_list = _parse_snapshot_file(bf, opts)
        base_units.extend(u_list)
        base_literals.extend(l_list)
        if hf is not None and (
            (bf.blob_sha is not None and bf.blob_sha == hf.blob_sha)
            or _normalize_eol(bf.content) == _normalize_eol(hf.content)
        ):
            parsed_cache[rel] = (u_list, l_list)

    for rel, hf in head_files.items():
        cached = parsed_cache.get(rel)
        if cached is not None:
            u_list, l_list = cached
        else:
            u_list, l_list = _parse_snapshot_file(hf, opts)
        head_units.extend(u_list)
        head_literals.extend(l_list)

    base_clones = detect_clones(base_units, near_threshold=opts.near_clone_threshold)
    head_clones = detect_clones(head_units, near_threshold=opts.near_clone_threshold)

    base_constants = aggregate_constants(
        base_literals, min_occurrences=opts.min_constant_occurrences
    )
    head_constants = aggregate_constants(
        head_literals, min_occurrences=opts.min_constant_occurrences
    )

    # Index units for drift & diff resolution
    base_unit_map = {
        _unit_key(u.file, u.start_line, u.end_line, u.symbol): u for u in base_units
    }
    head_units_by_file: dict[str, list[CandidateUnit]] = {}
    for hu in head_units:
        head_units_by_file.setdefault(hu.file, []).append(hu)

    # 1. Detect Clone Drift / Fix-Propagation Warnings and track surviving base->head links
    drifts: list[CloneDriftWarning] = []
    base_to_head_mapped: list[tuple[CloneFinding, Counter[tuple[str, str, str]]]] = []

    for bc in base_clones:
        group_base_units = [
            bu
            for occ in bc.occurrences
            if (
                bu := base_unit_map.get(
                    _unit_key(occ.file, occ.start_line, occ.end_line, occ.symbol)
                )
            )
            is not None
        ]
        unit_matches = _match_units_one_to_one(group_base_units, head_units_by_file, file_renames)

        mapped_head_counts: Counter[tuple[str, str, str]] = Counter()
        for matched_hu in unit_matches.values():
            mkey = (matched_hu.file, matched_hu.symbol or "<anonymous>", matched_hu.kind)
            mapped_head_counts[mkey] += 1
        base_to_head_mapped.append((bc, mapped_head_counts))

        touched_base_group = any(
            o.file in changed_paths or file_renames.get(o.file, o.file) in changed_paths
            for o in bc.occurrences
        )
        if not touched_base_group:
            continue

        changed_pairs: list[tuple[CloneDriftMember, CandidateUnit]] = []
        unchanged_pairs: list[tuple[CloneDriftMember, CandidateUnit]] = []
        any_structural_change = False

        for bu in group_base_units:
            bkey = _unit_key(bu.file, bu.start_line, bu.end_line, bu.symbol)
            target_hu = unit_matches.get(bkey)
            if target_hu is None:
                continue

            if bu.exact_hash != target_hu.exact_hash:
                structural = bu.normalized_hash != target_hu.normalized_hash
                if structural:
                    any_structural_change = True
                added, removed = _extract_snippet_diff(
                    base_files[bu.file].content if bu.file in base_files else None,
                    bu,
                    head_files[target_hu.file].content
                    if target_hu.file in head_files
                    else None,
                    target_hu,
                )
                changed_pairs.append(
                    (
                        CloneDriftMember(
                            file=target_hu.file,
                            symbol=target_hu.symbol,
                            start_line=target_hu.start_line,
                            end_line=target_hu.end_line,
                            changed=True,
                            structural_change=structural,
                            added_lines=added,
                            removed_lines=removed,
                        ),
                        target_hu,
                    )
                )
            else:
                unchanged_pairs.append(
                    (
                        CloneDriftMember(
                            file=target_hu.file,
                            symbol=target_hu.symbol,
                            start_line=target_hu.start_line,
                            end_line=target_hu.end_line,
                            changed=False,
                            structural_change=False,
                        ),
                        target_hu,
                    )
                )

        if changed_pairs and unchanged_pairs:
            # If the edit CONVERGED the changed clone(s) to match the unchanged sibling(s)
            # identically, the PR reconciled existing drift rather than introducing new drift.
            unchanged_exact_hashes = {hu.exact_hash for _, hu in unchanged_pairs}
            if len(unchanged_exact_hashes) == 1 and all(
                hu.exact_hash in unchanged_exact_hashes for _, hu in changed_pairs
            ):
                continue

            changed_members = tuple(m for m, _ in changed_pairs)
            unchanged_members = tuple(m for m, _ in unchanged_pairs)
            total_surviving = len(changed_members) + len(unchanged_members)
            severity: DriftSeverity = (
                "high" if (bc.similarity >= 0.90 and any_structural_change) else "medium"
            )
            primary_sym = changed_members[0].symbol
            summary = (
                f"{primary_sym} changed in {len(changed_members)} of "
                f"{total_surviving} structural clones"
            )
            action = (
                f"Review {len(unchanged_members)} unchanged sibling clone(s) for a possible "
                f"missing fix or guard, or extract a shared {bc.kind}."
            )
            drifts.append(
                CloneDriftWarning(
                    fingerprint=bc.fingerprint,
                    language=bc.language,
                    kind=bc.kind,
                    base_similarity=bc.similarity,
                    severity=severity,
                    summary=summary,
                    changed_members=changed_members,
                    unchanged_members=unchanged_members,
                    suggested_action=action,
                )
            )

    drifts.sort(
        key=lambda d: (
            0 if d.severity == "high" else 1,
            -len(d.unchanged_members),
            -d.base_similarity,
            d.fingerprint,
        )
    )

    # 2. Detect New or Expanded Clone Groups introduced in touched files (multiset-aware)
    new_clones: list[NewCloneFinding] = []
    for hc in head_clones:
        touched = tuple(sorted({o.file for o in hc.occurrences if o.file in changed_paths}))
        if not touched:
            continue
        head_counts: Counter[tuple[str, str, str]] = Counter(
            (o.file, o.symbol or "<anonymous>", str(hc.kind)) for o in hc.occurrences
        )

        matched_base: CloneFinding | None = None
        best_overlap = 0
        for bc, mapped_counts in base_to_head_mapped:
            if bc.language != hc.language or bc.kind != hc.kind:
                continue
            overlap = sum((head_counts & mapped_counts).values())
            if overlap > best_overlap:
                best_overlap = overlap
                matched_base = bc

        if matched_base is None or best_overlap < 2:
            # Brand new clone group (did not already exist as a >=2-member clone in base)
            new_clones.append(NewCloneFinding(status="new", clone=hc, touched_files=touched))
        elif len(hc.occurrences) > len(matched_base.occurrences):
            new_clones.append(NewCloneFinding(status="expanded", clone=hc, touched_files=touched))

    new_clones.sort(key=lambda item: (-item.clone.impact_score, item.clone.fingerprint))

    # 3. Detect New or Grown Magic Constants in touched files
    base_const_counts = {(c.kind, c.value): len(c.occurrences) for c in base_constants}
    new_constants: list[NewConstantFinding] = []
    for kc in head_constants:
        if not any(o.file in changed_paths for o in kc.occurrences):
            continue
        prev = base_const_counts.get((kc.kind, kc.value), 0)
        curr = len(kc.occurrences)
        if prev == 0:
            new_constants.append(
                NewConstantFinding(
                    status="new",
                    constant=kc,
                    base_occurrences=0,
                    head_occurrences=curr,
                )
            )
        elif curr > prev:
            new_constants.append(
                NewConstantFinding(
                    status="grown",
                    constant=kc,
                    base_occurrences=prev,
                    head_occurrences=curr,
                )
            )

    new_constants.sort(key=lambda item: (-item.constant.impact_score, item.constant.value))

    duration_ms = (time.perf_counter() - t0) * 1000.0
    return DiffReport(
        root=str(target),
        base_ref=base,
        head_ref=head_label,
        files_changed=len(changed_paths),
        existing_clone_groups=len(base_clones),
        new_clones=tuple(new_clones),
        clone_drifts=tuple(drifts),
        new_constants=tuple(new_constants),
        duration_ms=duration_ms,
    )
