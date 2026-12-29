"""Command-line interface for DryLens."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from drylens import __version__
from drylens.languages import parse_language_filter
from drylens.mcp_server import serve_stdio
from drylens.models import ScanOptions, ScanReport
from drylens.scanner import scan_directory


def format_report_text(report: ScanReport) -> str:
    lang_summary = ", ".join(f"{k}:{v}" for k, v in report.files_by_language.items()) or "none"
    lines = [
        f"DryLens v{__version__} - Multi-Language AST Refactor Radar",
        f"Scanned {report.files_scanned} file(s) [{lang_summary}] in {report.duration_ms:.1f}ms",
        "",
    ]
    if not report.top_refactors:
        lines.append("No high-leverage DRY refactors found above thresholds.")
        return "\n".join(lines)

    lines.append(f"Top {len(report.top_refactors)} Highest-Leverage Refactors:")
    lines.append("-" * 68)
    for rec in report.top_refactors:
        lines.append(
            f"#{rec.rank} [{rec.category.upper()}] score={rec.impact_score:.1f} | {rec.title}"
        )
        lines.append(f"   Action: {rec.action}")
        for loc in rec.locations[:4]:
            sym = f" ({loc.symbol})" if loc.symbol else ""
            lines.append(f"   - {loc.file}:{loc.start_line}-{loc.end_line}{sym}")
        if len(rec.locations) > 4:
            lines.append(f"   - ... and {len(rec.locations) - 4} more location(s)")
        lines.append("")

    lines.append(
        f"Totals: {len(report.clones)} structural clone group(s), "
        f"{len(report.constants)} extractable constant group(s)."
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drylens",
        description="Tree-sitter CLI & MCP server that ranks the highest-leverage DRY refactors.",
    )
    parser.add_argument("--version", action="version", version=f"drylens {__version__}")
    sub = parser.add_subparsers(dest="command")

    scan_p = sub.add_parser("scan", help="Scan a directory or file for top DRY refactors")
    scan_p.add_argument("path", nargs="?", default=".", help="Target path to scan (default: .)")
    scan_p.add_argument("--top", type=int, default=5, help="Number of top refactors to display")
    scan_p.add_argument(
        "--lang",
        default=None,
        help="Comma-separated languages (ts,tsx,py,swift,kt)",
    )
    scan_p.add_argument("--min-lines", type=int, default=6, help="Minimum lines per clone unit")
    scan_p.add_argument(
        "--min-occurrences",
        type=int,
        default=3,
        help="Minimum occurrences per extractable constant",
    )
    scan_p.add_argument("--include-tests", action="store_true", help="Include test files")
    scan_p.add_argument("--json", action="store_true", help="Emit structured JSON output")
    scan_p.add_argument(
        "--fail-on-score",
        type=float,
        default=None,
        help="Exit with code 1 if max impact score >= threshold (for CI gates)",
    )

    sub.add_parser("mcp", help="Run DryLens stdio JSON-RPC 2.0 MCP server")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "mcp":
        return serve_stdio()

    if args.command == "scan":
        try:
            langs = parse_language_filter(args.lang)
            opts = ScanOptions(
                languages=langs,
                top=max(1, args.top),
                min_clone_lines=max(3, args.min_lines),
                min_constant_occurrences=max(2, args.min_occurrences),
                include_tests=bool(args.include_tests),
            )
            report = scan_directory(Path(args.path), opts)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2

        if args.json:
            print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(format_report_text(report))

        if args.fail_on_score is not None and report.max_impact_score >= args.fail_on_score:
            return 1
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
