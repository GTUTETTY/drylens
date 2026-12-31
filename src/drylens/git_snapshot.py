"""Fast, read-only Git snapshot reader for DryLens PR diff & clone drift analysis."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from drylens.languages import detect_language
from drylens.models import LanguageId
from drylens.walker import IGNORED_DIRS, collect_source_files, is_test_path


class GitSnapshotError(RuntimeError):
    """Raised when git metadata or snapshot objects cannot be read cleanly."""


@dataclass(frozen=True)
class SnapshotFile:
    rel_path: str
    lang_id: LanguageId
    content: bytes
    blob_sha: str | None = None


def _run_git(
    cwd: Path,
    args: list[str],
    *,
    input_bytes: bytes | None = None,
) -> bytes:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        input=input_bytes,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise GitSnapshotError(f"git {' '.join(args)} failed: {err or f'exit {proc.returncode}'}")
    return proc.stdout


def resolve_git_context(target: Path) -> tuple[Path, str]:
    """Return `(git_root, posix_subpath_from_git_root)` for `target`."""
    resolved = target.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Path does not exist: {resolved}")
    probe_dir = resolved if resolved.is_dir() else resolved.parent
    raw_root = _run_git(probe_dir, ["rev-parse", "--show-toplevel"]).decode("utf-8").strip()
    git_root = Path(raw_root).resolve()
    try:
        rel = resolved.relative_to(git_root).as_posix()
    except ValueError as exc:
        raise GitSnapshotError(f"{resolved} is not inside git root {git_root}") from exc
    return git_root, "" if rel == "." else rel


def validate_git_ref(git_root: Path, ref: str) -> str:
    """Validate and resolve a git ref to its full commit SHA safely."""
    cleaned = ref.strip()
    if not cleaned or cleaned.startswith("-"):
        raise GitSnapshotError(f"Invalid git ref: {ref!r}")
    out = _run_git(git_root, ["rev-parse", "--verify", "--end-of-options", f"{cleaned}^{{commit}}"])
    return out.decode("utf-8").strip()


def _is_ignored_rel_path(rel_path: str) -> bool:
    parts = rel_path.replace("\\", "/").split("/")
    return any(p in IGNORED_DIRS or p.startswith(".") for p in parts[:-1])


def _strip_subpath(repo_rel: str, subpath: str) -> str | None:
    if not subpath:
        return repo_rel
    if repo_rel == subpath:
        return Path(repo_rel).name
    prefix = f"{subpath}/"
    if repo_rel.startswith(prefix):
        return repo_rel[len(prefix) :]
    return None


def _batch_read_blobs(git_root: Path, shas: list[str]) -> dict[str, bytes]:
    """Read arbitrary git blobs in a single `git cat-file --batch` invocation."""
    if not shas:
        return {}
    unique_shas = list(dict.fromkeys(shas))
    stdin_payload = ("\n".join(unique_shas) + "\n").encode("ascii")
    raw = _run_git(git_root, ["cat-file", "--batch"], input_bytes=stdin_payload)

    result: dict[str, bytes] = {}
    pos = 0
    total = len(raw)
    for expected_sha in unique_shas:
        nl = raw.find(b"\n", pos)
        if nl == -1:
            raise GitSnapshotError("Unexpected EOF while parsing `git cat-file --batch` output.")
        header = raw[pos:nl].decode("utf-8", errors="replace")
        pos = nl + 1
        parts = header.split(" ")
        if len(parts) >= 2 and parts[1] == "missing":
            continue
        if len(parts) < 3:
            raise GitSnapshotError(f"Malformed git cat-file header: {header!r}")
        if parts[0] != expected_sha:
            raise GitSnapshotError(
                f"Unexpected git cat-file object {parts[0]!r} (expected {expected_sha!r})."
            )
        size = int(parts[2])
        if pos + size > total:
            raise GitSnapshotError(
                f"Truncated git blob for {expected_sha}: expected {size} bytes, got {total - pos}."
            )
        blob_bytes = raw[pos : pos + size]
        pos += size
        if pos < total and raw[pos : pos + 1] == b"\n":
            pos += 1
        result[expected_sha] = blob_bytes
    return result


def load_git_ref_files(
    git_root: Path,
    subpath: str,
    commit_sha: str,
    *,
    allowed_languages: frozenset[LanguageId],
    include_tests: bool = False,
    max_files: int = 2500,
    max_file_bytes: int = 512_000,
) -> dict[str, SnapshotFile]:
    """Load filtered source files at a git commit without modifying the worktree."""
    cmd = ["ls-tree", "-r", "-l", "-z", commit_sha]
    if subpath:
        cmd.extend(["--", subpath])
    raw = _run_git(git_root, cmd)

    entries: list[tuple[str, LanguageId, str]] = []
    for record in raw.split(b"\0"):
        if not record:
            continue
        tab = record.find(b"\t")
        if tab == -1:
            continue
        meta = record[:tab].decode("utf-8", errors="replace").split()
        repo_rel = record[tab + 1 :].decode("utf-8", errors="replace")
        if len(meta) < 4 or meta[1] != "blob":
            continue
        blob_sha = meta[2]
        size_str = meta[3]
        if size_str == "-":
            continue
        size = int(size_str)
        if size > max_file_bytes:
            continue

        rel = _strip_subpath(repo_rel, subpath)
        if rel is None or _is_ignored_rel_path(rel):
            continue
        lang = detect_language(Path(rel))
        if lang is None or lang not in allowed_languages:
            continue
        if not include_tests and is_test_path(rel):
            continue
        entries.append((rel, lang, blob_sha))
        if len(entries) >= max_files:
            break

    blobs = _batch_read_blobs(git_root, [sha for _, _, sha in entries])
    files: dict[str, SnapshotFile] = {}
    for rel, lang, sha in entries:
        content = blobs.get(sha)
        if content is not None:
            files[rel] = SnapshotFile(rel_path=rel, lang_id=lang, content=content, blob_sha=sha)
    return files


def load_worktree_files(
    target: Path,
    *,
    allowed_languages: frozenset[LanguageId],
    include_tests: bool = False,
    max_files: int = 2500,
    max_file_bytes: int = 512_000,
) -> dict[str, SnapshotFile]:
    """Load current working tree source files using DryLens's standard walker."""
    collected = collect_source_files(
        target,
        allowed_languages=allowed_languages,
        include_tests=include_tests,
        max_files=max_files,
        max_file_bytes=max_file_bytes,
    )
    files: dict[str, SnapshotFile] = {}
    for abs_path, rel, lang in collected:
        try:
            content = abs_path.read_bytes()
        except OSError:
            continue
        files[rel] = SnapshotFile(rel_path=rel, lang_id=lang, content=content, blob_sha=None)
    return files


def compute_changed_paths(
    git_root: Path,
    subpath: str,
    base_sha: str,
    head_sha: str | None,
) -> set[str]:
    """Return set of `rel_path`s modified, added, or renamed between `base` and `head`/worktree."""
    changed: set[str] = set()
    diff_args = ["diff", "--name-only", "-z", base_sha]
    if head_sha is not None:
        diff_args.append(head_sha)
    if subpath:
        diff_args.extend(["--", subpath])

    raw_diff = _run_git(git_root, diff_args)
    for item in raw_diff.split(b"\0"):
        if not item:
            continue
        repo_rel = item.decode("utf-8", errors="replace")
        rel = _strip_subpath(repo_rel, subpath)
        if rel is not None:
            changed.add(rel)

    # When inspecting working tree (head_sha is None), include untracked non-ignored files too
    if head_sha is None:
        untracked_args = ["ls-files", "--others", "--exclude-standard", "-z"]
        if subpath:
            untracked_args.extend(["--", subpath])
        raw_untracked = _run_git(git_root, untracked_args)
        for item in raw_untracked.split(b"\0"):
            if not item:
                continue
            repo_rel = item.decode("utf-8", errors="replace")
            rel = _strip_subpath(repo_rel, subpath)
            if rel is not None:
                changed.add(rel)

    return changed


def compute_renamed_paths(
    git_root: Path,
    subpath: str,
    base_sha: str,
    head_sha: str | None,
) -> dict[str, str]:
    """Return `{old_rel_path: new_rel_path}` for git-detected file renames."""
    args = ["diff", "-M", "--name-status", "-z", base_sha]
    if head_sha is not None:
        args.append(head_sha)
    if subpath:
        args.extend(["--", subpath])

    raw = _run_git(git_root, args)
    tokens = [tok.decode("utf-8", errors="replace") for tok in raw.split(b"\0") if tok]
    renames: dict[str, str] = {}
    idx = 0
    while idx < len(tokens):
        status = tokens[idx]
        idx += 1
        if status.startswith(("R", "C")):
            if idx + 1 >= len(tokens):
                break
            old_repo_rel = tokens[idx]
            new_repo_rel = tokens[idx + 1]
            idx += 2
            if status.startswith("R"):
                old_rel = _strip_subpath(old_repo_rel, subpath)
                new_rel = _strip_subpath(new_repo_rel, subpath)
                if old_rel is not None and new_rel is not None:
                    renames[old_rel] = new_rel
        else:
            if idx < len(tokens):
                idx += 1
    return renames
