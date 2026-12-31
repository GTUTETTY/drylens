"""Typed data models for DryLens scan results and refactor recommendations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

LanguageId = Literal["typescript", "tsx", "python", "swift", "kotlin"]
ConstantKind = Literal["color", "url", "dimension", "number", "string"]
CloneKind = Literal["ui-component", "function"]
CloneMatchType = Literal["exact", "renamed", "near"]
RefactorCategory = Literal["ui-component", "function", "constant"]


@dataclass(frozen=True)
class Occurrence:
    file: str
    start_line: int
    end_line: int
    symbol: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "file": self.file,
            "startLine": self.start_line,
            "endLine": self.end_line,
        }
        if self.symbol:
            out["symbol"] = self.symbol
        return out


@dataclass(frozen=True)
class ConstantFinding:
    value: str
    kind: ConstantKind
    suggested_name: str
    languages: tuple[str, ...]
    occurrences: tuple[Occurrence, ...]
    file_count: int
    impact_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "kind": self.kind,
            "suggestedName": self.suggested_name,
            "languages": list(self.languages),
            "occurrenceCount": len(self.occurrences),
            "fileCount": self.file_count,
            "impactScore": self.impact_score,
            "occurrences": [o.to_dict() for o in self.occurrences[:10]],
        }


@dataclass(frozen=True)
class CloneFinding:
    fingerprint: str
    language: str
    kind: CloneKind
    match_type: CloneMatchType
    similarity: float
    avg_lines: int
    estimated_lines_saved: int
    file_count: int
    impact_score: float
    occurrences: tuple[Occurrence, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "language": self.language,
            "kind": self.kind,
            "matchType": self.match_type,
            "similarity": self.similarity,
            "avgLines": self.avg_lines,
            "estimatedLinesSaved": self.estimated_lines_saved,
            "occurrenceCount": len(self.occurrences),
            "fileCount": self.file_count,
            "impactScore": self.impact_score,
            "occurrences": [o.to_dict() for o in self.occurrences[:10]],
        }


@dataclass(frozen=True)
class RefactorRecommendation:
    rank: int
    category: RefactorCategory
    impact_score: float
    title: str
    action: str
    languages: tuple[str, ...]
    file_count: int
    occurrence_count: int
    estimated_lines_saved: int
    locations: tuple[Occurrence, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "category": self.category,
            "impactScore": self.impact_score,
            "title": self.title,
            "action": self.action,
            "languages": list(self.languages),
            "fileCount": self.file_count,
            "occurrenceCount": self.occurrence_count,
            "estimatedLinesSaved": self.estimated_lines_saved,
            "locations": [loc.to_dict() for loc in self.locations[:8]],
        }


@dataclass(frozen=True)
class ScanOptions:
    languages: tuple[LanguageId, ...] = ("typescript", "tsx", "python", "swift", "kotlin")
    top: int = 5
    min_clone_lines: int = 6
    min_clone_nodes: int = 24
    min_constant_occurrences: int = 3
    near_clone_threshold: float = 0.82
    include_tests: bool = False
    max_files: int = 2500
    max_file_bytes: int = 512_000


@dataclass(frozen=True)
class ScanReport:
    root: str
    files_scanned: int
    files_by_language: dict[str, int]
    duration_ms: float
    top_refactors: tuple[RefactorRecommendation, ...] = field(default_factory=tuple)
    constants: tuple[ConstantFinding, ...] = field(default_factory=tuple)
    clones: tuple[CloneFinding, ...] = field(default_factory=tuple)
    max_impact_score: float = 0.0

    def to_dict(self, *, max_constants: int = 15, max_clones: int = 15) -> dict[str, Any]:
        from drylens import __version__

        return {
            "tool": "drylens",
            "version": __version__,
            "root": self.root,
            "filesScanned": self.files_scanned,
            "filesByLanguage": self.files_by_language,
            "durationMs": round(self.duration_ms, 2),
            "maxImpactScore": self.max_impact_score,
            "topRefactors": [r.to_dict() for r in self.top_refactors],
            "constantsCount": len(self.constants),
            "clonesCount": len(self.clones),
            "constants": [c.to_dict() for c in self.constants[:max_constants]],
            "clones": [c.to_dict() for c in self.clones[:max_clones]],
        }
