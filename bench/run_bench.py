"""Reproducible local benchmark for DryLens scan and PR diff performance."""

from __future__ import annotations

import argparse
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

from drylens.diff import diff_git_refs
from drylens.models import ScanOptions
from drylens.scanner import scan_directory


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, check=True)


def run_synthetic_benchmark(file_count: int = 120) -> None:
    """Create a reproducible multi-language repo (TS/Py/Swift/Kotlin) and measure scan + diff."""
    with tempfile.TemporaryDirectory(prefix="drylens-bench-") as tmp:
        root = Path(tmp)
        _git(root, "init", "-b", "main")
        _git(root, "config", "user.email", "bench@example.com")
        _git(root, "config", "user.name", "DryLens Bench")
        _git(root, "config", "commit.gpgsign", "false")

        per_lang = max(1, file_count // 4)
        for i in range(per_lang):
            (root / f"py_mod_{i}.py").write_text(
                f"""def compute_{i}(amount: int, fee: int) -> int:
    total = amount + fee + {1000 + (i % 7)}
    if total > 2500:
        return total - 150
    if total > 1200:
        return total - 50
    return total
""",
                encoding="utf-8",
            )
            (root / f"ts_mod_{i}.ts").write_text(
                f"""export function normalize_{i}(raw: string): string[] {{
  const clean = raw.trim();
  if (!clean) {{
    return [];
  }}
  const parts = clean.split(",");
  return parts.map((p) => p.trim()).filter((p) => p.length > {i % 5});
}}
""",
                encoding="utf-8",
            )
            (root / f"View_{i}.swift").write_text(
                f"""import SwiftUI

struct CardView_{i}: View {{
    let title: String
    let subtitle: String
    var body: some View {{
        VStack(alignment: .leading, spacing: 16) {{
            Text(title).font(.headline).foregroundColor(Color(hex: "#1E293B"))
            Text(subtitle).font(.subheadline).padding({12 + (i % 3) * 4})
        }}
        .padding(16)
    }}
}}
""",
                encoding="utf-8",
            )
            (root / f"Comp_{i}.kt").write_text(
                f"""package app.ui
import androidx.compose.runtime.Composable

@Composable
fun Banner_{i}(title: String, detail: String) {{
    Column(modifier = Modifier.padding(16.dp)) {{
        Text(text = title, color = Color(0xFF1E293B))
        Spacer(modifier = Modifier.height({12 + (i % 3) * 4}.dp))
        Text(text = detail, color = Color(0xFF1E293B))
    }}
}}
""",
                encoding="utf-8",
            )

        _git(root, "add", "-A")
        _git(root, "commit", "-m", "base synthetic repo")

        # Introduce 1 real operator fix in a single clone copy
        raw_py0 = (root / "py_mod_0.py").read_text(encoding="utf-8")
        patched = raw_py0.replace("total > 2500", "total >= 2500")
        (root / "py_mod_0.py").write_text(patched, encoding="utf-8")
        _git(root, "add", "py_mod_0.py")
        _git(root, "commit", "-m", "fix boundary condition in one copy")

        scan_report = scan_directory(root, ScanOptions(top=5))
        diff_report = diff_git_refs(root, base="HEAD~1", head="HEAD")
        fps = scan_report.files_scanned / max(0.001, scan_report.duration_ms / 1000.0)
        py_ver = sys.version.split()[0]

        print("DryLens Reproducible Synthetic Benchmark")
        print(f"Runtime     : Python {py_ver} ({platform.system()} {platform.machine()})")
        print(f"Files       : {scan_report.files_scanned} ({scan_report.files_by_language})")
        print(
            f"1. Full scan: {scan_report.duration_ms:.1f} ms "
            f"({fps:.1f} files/s, "
            f"{len(scan_report.clones)} clone groups, {len(scan_report.constants)} constants)"
        )
        print(
            f"2. PR diff  : {diff_report.duration_ms:.1f} ms "
            f"(1 changed file, {len(diff_report.clone_drifts)} drift warning(s), "
            f"{diff_report.high_drift_count} high)"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run DryLens reproducible benchmark.")
    parser.add_argument("--files", type=int, default=120, help="Synthetic repo file count")
    parser.add_argument("--repo", type=str, default=None, help="Optional real git repo path")
    parser.add_argument("--base", type=str, default="HEAD~5", help="Base ref for --repo diff")
    args = parser.parse_args()

    if args.repo:
        target = Path(args.repo).resolve()
        scan_r = scan_directory(target, ScanOptions(top=5))
        diff_r = diff_git_refs(target, base=args.base, head="HEAD")
        print(f"Repo        : {target}")
        print(
            f"Scan        : {scan_r.files_scanned} files in {scan_r.duration_ms:.1f} ms "
            f"({len(scan_r.clones)} clones, {len(scan_r.constants)} constants)"
        )
        print(
            f"Diff ({args.base}..HEAD): {diff_r.files_changed} changed files in "
            f"{diff_r.duration_ms:.1f} ms ({len(diff_r.clone_drifts)} drift warnings, "
            f"{len(diff_r.new_clones)} new clones)"
        )
        return 0

    run_synthetic_benchmark(args.files)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
