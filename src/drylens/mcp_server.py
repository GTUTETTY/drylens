"""Zero-dependency JSON-RPC 2.0 stdio MCP server for DryLens."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from drylens import __version__
from drylens.diff import diff_git_refs
from drylens.languages import parse_language_filter
from drylens.models import ScanOptions
from drylens.scanner import scan_directory

SERVER_NAME = "drylens"
SERVER_VERSION = __version__
PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "drylens_top_refactors",
        "description": (
            "Scan a codebase (TypeScript/TSX, Python, Swift/SwiftUI, Kotlin/Compose) "
            "using Tree-sitter AST analysis and return the Top N highest-leverage DRY "
            "refactors combining duplicate UI components, duplicate functions, and "
            "extractable magic constants / design tokens."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute or relative directory/file path to scan.",
                },
                "top": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 25,
                    "default": 5,
                    "description": "Maximum number of top refactors to return.",
                },
                "languages": {
                    "type": "string",
                    "description": "Optional comma-separated filter (e.g. 'swift,kt,ts,py').",
                },
                "includeTests": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include test files in scan.",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "drylens_scan_constants",
        "description": (
            "Find extractable magic constants and design-token drift (repeated hex colors, "
            "padding/spacing dimensions, API URLs, numeric thresholds, config strings) "
            "across TypeScript/TSX, Python, Swift, and Kotlin."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory or file path to scan."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
                "minOccurrences": {"type": "integer", "minimum": 2, "maximum": 50, "default": 3},
                "languages": {"type": "string", "description": "Optional language filter."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "drylens_scan_clones",
        "description": (
            "Detect structural AST clones (Type-1 exact, Type-2 renamed, Type-3 near) "
            "for SwiftUI Views, Jetpack Compose @Composables, React TSX components, and "
            "functions across TypeScript, Python, Swift, and Kotlin."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory or file path to scan."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
                "minLines": {"type": "integer", "minimum": 3, "maximum": 100, "default": 6},
                "languages": {"type": "string", "description": "Optional language filter."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "drylens_diff",
        "description": (
            "Analyze a git diff or PR between base and head (or WORKTREE) to report "
            "new/expanded structural clones, clone drift (fix-propagation warnings where "
            "one copy of a clone changed while siblings stayed stale), and new magic constants."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Git repo or subdirectory path."},
                "base": {
                    "type": "string",
                    "default": "HEAD~1",
                    "description": "Base git ref (e.g. origin/main, HEAD~1).",
                },
                "head": {
                    "type": "string",
                    "default": "WORKTREE",
                    "description": "Head git ref or 'WORKTREE' for current working directory.",
                },
                "languages": {"type": "string", "description": "Optional language filter."},
                "includeTests": {"type": "boolean", "default": False},
            },
            "required": ["path"],
        },
    },
    {
        "name": "drylens_clone_drift",
        "description": (
            "Check a git diff or PR specifically for fix-propagation / clone drift warnings: "
            "cases where a bug fix or guard was added to one structural clone while sibling "
            "copies in other files remained untouched."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Git repo or subdirectory path."},
                "base": {
                    "type": "string",
                    "default": "HEAD~1",
                    "description": "Base git ref (e.g. origin/main, HEAD~1).",
                },
                "head": {
                    "type": "string",
                    "default": "WORKTREE",
                    "description": "Head git ref or 'WORKTREE' for current working directory.",
                },
                "languages": {"type": "string", "description": "Optional language filter."},
            },
            "required": ["path"],
        },
    },
]


def _make_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _make_tool_result(
    req_id: Any, payload: dict[str, Any], *, is_error: bool = False
) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
            "isError": is_error,
        },
    }


def _expect_optional_str(args: dict[str, Any], key: str, default: str | None = None) -> str | None:
    if key not in args:
        return default
    val = args[key]
    if val is None:
        if default is not None:
            raise ValueError(f"Argument '{key}' must be a non-empty string.")
        return None
    if not isinstance(val, str):
        raise ValueError(f"Argument '{key}' must be a string.")
    return val


def _expect_bool(args: dict[str, Any], key: str, default: bool = False) -> bool:
    if key not in args:
        return default
    val = args[key]
    if not isinstance(val, bool):
        raise ValueError(f"Argument '{key}' must be a boolean.")
    return val


def _expect_int(
    args: dict[str, Any], key: str, *, default: int, minimum: int, maximum: int
) -> int:
    if key not in args:
        return default
    val = args[key]
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"Argument '{key}' must be an integer.")
    return max(minimum, min(maximum, val))


def handle_jsonrpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one parsed JSON-RPC 2.0 request and return a response dict (or None)."""
    method = msg.get("method")
    req_id = msg.get("id")
    raw_params = msg.get("params")

    if not isinstance(method, str):
        return _make_error(req_id, -32600, "Invalid Request: missing method.")

    # Notifications have no id and expect no reply
    if req_id is None and method.startswith("notifications/"):
        return None

    if raw_params is None:
        params: dict[str, Any] = {}
    elif isinstance(raw_params, dict):
        params = raw_params
    else:
        return _make_error(req_id, -32602, "Invalid params: expected JSON object.")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments")
        if args is None:
            args = {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return _make_error(req_id, -32602, "Invalid tools/call parameters.")
        try:
            raw_path = args.get("path")
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError("Argument 'path' must be a non-empty string.")
            target = Path(raw_path).resolve()
            raw_langs = _expect_optional_str(args, "languages", None)
            langs = parse_language_filter(raw_langs)

            if name == "drylens_top_refactors":
                top = _expect_int(args, "top", default=5, minimum=1, maximum=25)
                include_tests = _expect_bool(args, "includeTests", False)
                report = scan_directory(
                    target,
                    ScanOptions(languages=langs, top=top, include_tests=include_tests),
                )
                return _make_tool_result(
                    req_id,
                    {
                        "root": report.root,
                        "filesScanned": report.files_scanned,
                        "filesByLanguage": report.files_by_language,
                        "durationMs": round(report.duration_ms, 2),
                        "topRefactors": [r.to_dict() for r in report.top_refactors],
                    },
                )

            if name == "drylens_scan_constants":
                limit = _expect_int(args, "limit", default=15, minimum=1, maximum=50)
                min_occ = _expect_int(args, "minOccurrences", default=3, minimum=2, maximum=50)
                report = scan_directory(
                    target,
                    ScanOptions(languages=langs, min_constant_occurrences=min_occ),
                )
                return _make_tool_result(
                    req_id,
                    {
                        "root": report.root,
                        "filesScanned": report.files_scanned,
                        "totalConstantsFound": len(report.constants),
                        "constants": [c.to_dict() for c in report.constants[:limit]],
                    },
                )

            if name == "drylens_scan_clones":
                limit = _expect_int(args, "limit", default=15, minimum=1, maximum=50)
                min_lines = _expect_int(args, "minLines", default=6, minimum=3, maximum=100)
                report = scan_directory(
                    target,
                    ScanOptions(languages=langs, min_clone_lines=min_lines),
                )
                return _make_tool_result(
                    req_id,
                    {
                        "root": report.root,
                        "filesScanned": report.files_scanned,
                        "totalClonesFound": len(report.clones),
                        "clones": [c.to_dict() for c in report.clones[:limit]],
                    },
                )

            if name == "drylens_diff":
                base_ref = _expect_optional_str(args, "base", "HEAD~1")
                raw_head = _expect_optional_str(args, "head", "WORKTREE")
                assert base_ref is not None and raw_head is not None
                head_ref = None if raw_head.upper() == "WORKTREE" else raw_head
                include_tests = _expect_bool(args, "includeTests", False)
                diff_report = diff_git_refs(
                    target,
                    base=base_ref,
                    head=head_ref,
                    options=ScanOptions(languages=langs, include_tests=include_tests),
                )
                return _make_tool_result(req_id, diff_report.to_dict())

            if name == "drylens_clone_drift":
                base_ref = _expect_optional_str(args, "base", "HEAD~1")
                raw_head = _expect_optional_str(args, "head", "WORKTREE")
                assert base_ref is not None and raw_head is not None
                head_ref = None if raw_head.upper() == "WORKTREE" else raw_head
                diff_report = diff_git_refs(
                    target,
                    base=base_ref,
                    head=head_ref,
                    options=ScanOptions(languages=langs),
                )
                return _make_tool_result(
                    req_id,
                    {
                        "root": diff_report.root,
                        "baseRef": diff_report.base_ref,
                        "headRef": diff_report.head_ref,
                        "filesChanged": diff_report.files_changed,
                        "cloneDriftWarnings": len(diff_report.clone_drifts),
                        "highSeverityDrifts": diff_report.high_drift_count,
                        "cloneDrifts": [d.to_dict() for d in diff_report.clone_drifts],
                    },
                )

            return _make_error(req_id, -32601, f"Unknown tool: {name}")
        except Exception as exc:
            return _make_tool_result(req_id, {"error": str(exc)}, is_error=True)

    return _make_error(req_id, -32601, f"Method not found: {method}")


def serve_stdio(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> int:
    """Run newline-delimited JSON-RPC 2.0 MCP server loop over stdio."""
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp: dict[str, Any] | None = _make_error(None, -32700, f"Parse error: {exc}")
        else:
            if not isinstance(msg, dict):
                resp = _make_error(None, -32600, "Invalid Request: expected JSON object.")
            else:
                try:
                    resp = handle_jsonrpc_message(msg)
                except Exception as exc:
                    resp = _make_error(msg.get("id"), -32603, f"Internal error: {exc}")
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0
