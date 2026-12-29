"""Fast, noise-free source file walker for multi-language repositories."""

from __future__ import annotations

import os
from pathlib import Path

from drylens.languages import detect_language
from drylens.models import LanguageId

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        ".build",
        "out",
        ".next",
        ".nuxt",
        ".turbo",
        "coverage",
        "Pods",
        "DerivedData",
        ".gradle",
        "target",
        "vendor",
        ".idea",
        ".vscode",
        ".xcassets",
    }
)

TEST_DIR_NAMES: frozenset[str] = frozenset(
    {"test", "tests", "__tests__", "spec", "specs", "androidTest", "uitests", "fixtures"}
)


def is_test_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    parts = [p.lower() for p in norm.split("/")]
    if any(p in TEST_DIR_NAMES for p in parts[:-1]):
        return True
    name = parts[-1]
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
        or name.endswith("tests.swift")
        or name.endswith("test.swift")
        or name.endswith("tests.kt")
        or name.endswith("test.kt")
    )


def collect_source_files(
    root: Path,
    *,
    allowed_languages: frozenset[LanguageId],
    include_tests: bool = False,
    max_files: int = 2500,
    max_file_bytes: int = 512_000,
) -> list[tuple[Path, str, LanguageId]]:
    """Return sorted list of `(abs_path, posix_rel_path, language_id)`."""
    resolved = root.resolve()
    if resolved.is_file():
        lang = detect_language(resolved)
        if lang is None or lang not in allowed_languages:
            return []
        return [(resolved, resolved.name, lang)]

    collected: list[tuple[Path, str, LanguageId]] = []
    for dirpath, dirnames, filenames in os.walk(resolved):
        dirnames[:] = sorted(
            d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".")
        )
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            lang = detect_language(fpath)
            if lang is None or lang not in allowed_languages:
                continue
            rel = fpath.relative_to(resolved).as_posix()
            if not include_tests and is_test_path(rel):
                continue
            try:
                if fpath.stat().st_size > max_file_bytes:
                    continue
            except OSError:
                continue
            collected.append((fpath, rel, lang))
            if len(collected) >= max_files:
                return collected
    return collected
