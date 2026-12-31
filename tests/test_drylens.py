"""Comprehensive tests for DryLens across Swift, Kotlin, TypeScript/TSX, Python, CLI, and MCP."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from drylens.cli import main
from drylens.mcp_server import handle_jsonrpc_message, serve_stdio
from drylens.models import ScanOptions
from drylens.scanner import scan_directory


def _write(base: Path, rel: str, content: str) -> None:
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def test_swiftui_detects_duplicated_views_and_design_tokens_without_false_positives(
    tmp_path: Path,
) -> None:
    _write(
        tmp_path,
        "ios/Theme.swift",
        """
import SwiftUI

enum Theme {
    static let brandHex = "#1E293B"
    static let standardPadding = 16
}
""",
    )
    _write(
        tmp_path,
        "ios/ProfileCard.swift",
        """
import SwiftUI

struct ProfileCard: View {
    let title: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(title)
                .font(.headline)
                .foregroundColor(Color(hex: "#1E293B"))
            Text(subtitle)
                .font(.subheadline)
                .foregroundColor(Color(hex: "#1E293B"))
        }
        .padding(16)
        .cornerRadius(12)
    }
}
""",
    )
    _write(
        tmp_path,
        "ios/BillingCard.swift",
        """
import SwiftUI

struct BillingCard: View {
    let heading: String
    let note: String

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(heading)
                .font(.headline)
                .foregroundColor(Color(hex: "#1E293B"))
            Text(note)
                .font(.subheadline)
                .foregroundColor(Color(hex: "#1E293B"))
        }
        .padding(16)
        .cornerRadius(12)
    }
}
""",
    )

    report = scan_directory(tmp_path, ScanOptions(languages=("swift",), top=5))
    assert report.files_scanned == 3

    ui_clones = [c for c in report.clones if c.kind == "ui-component"]
    assert len(ui_clones) == 1
    assert ui_clones[0].language == "swift"
    assert ui_clones[0].match_type == "renamed"
    assert {o.symbol for o in ui_clones[0].occurrences} == {"ProfileCard", "BillingCard"}

    # Hex color #1E293B appears 4 times across 2 views; Theme.swift static let must be excluded!
    color_findings = [c for c in report.constants if c.kind == "color" and c.value == "#1E293B"]
    assert len(color_findings) == 1
    assert all("Theme.swift" not in o.file for o in color_findings[0].occurrences)

    # Spacing/padding 16 detected as dimension
    dim_findings = [c for c in report.constants if c.kind == "dimension" and c.value == "16"]
    assert len(dim_findings) == 1


def test_kotlin_compose_detects_duplicated_composables_and_dp_tokens(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "android/Tokens.kt",
        """
package app.ui

const val BRAND_COLOR = 0xFF1E293B
const val STANDARD_GAP = 16
""",
    )
    _write(
        tmp_path,
        "android/HomeBanner.kt",
        """
package app.ui
import androidx.compose.runtime.Composable

@Composable
fun HomeBanner(title: String, detail: String) {
    Column(modifier = Modifier.padding(16.dp)) {
        Text(text = title, color = Color(0xFF1E293B))
        Spacer(modifier = Modifier.height(16.dp))
        Text(text = detail, color = Color(0xFF1E293B))
        Divider(thickness = 12.dp)
    }
}
""",
    )
    _write(
        tmp_path,
        "android/AccountBanner.kt",
        """
package app.ui
import androidx.compose.runtime.Composable

@Composable
fun AccountBanner(header: String, body: String) {
    Column(modifier = Modifier.padding(16.dp)) {
        Text(text = header, color = Color(0xFF1E293B))
        Spacer(modifier = Modifier.height(16.dp))
        Text(text = body, color = Color(0xFF1E293B))
        Divider(thickness = 12.dp)
    }
}
""",
    )

    report = scan_directory(tmp_path, ScanOptions(languages=("kotlin",), top=5))
    ui_clones = [c for c in report.clones if c.kind == "ui-component"]
    assert len(ui_clones) == 1
    assert ui_clones[0].language == "kotlin"
    assert {o.symbol for o in ui_clones[0].occurrences} == {"HomeBanner", "AccountBanner"}

    dp_findings = [c for c in report.constants if c.kind == "dimension" and c.value == "16.dp"]
    assert len(dp_findings) == 1
    color_findings = [c for c in report.constants if c.kind == "color" and c.value == "0XFF1E293B"]
    assert len(color_findings) == 1
    assert all("Tokens.kt" not in o.file for o in color_findings[0].occurrences)


def test_tsx_and_python_detect_clones_and_ignore_noise(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "web/MetricCard.tsx",
        """
import React from "react";
const IGNORED_CONST = "https://api.acme.dev/v1/metrics";

export function MetricCard({ label, total }: { label: string; total: number }) {
  "use client";
  return (
    <section className="card-shell" style={{ borderColor: "#2563EB" }}>
      <header className="card-head">{label}</header>
      <strong className="card-value">{total}</strong>
      <a href="https://api.acme.dev/v1/metrics">Details</a>
    </section>
  );
}
""",
    )
    _write(
        tmp_path,
        "web/StatCard.tsx",
        """
import React from "react";

export function StatCard({ heading, count }: { heading: string; count: number }) {
  return (
    <section className="card-shell" style={{ borderColor: "#2563EB" }}>
      <header className="card-head">{heading}</header>
      <strong className="card-value">{count}</strong>
      <a href="https://api.acme.dev/v1/metrics">Details</a>
    </section>
  );
}
""",
    )
    _write(
        tmp_path,
        "web/extra.ts",
        """
export async function fetchMetrics() {
  console.log("ignore log line #2563EB");
  const first = await fetch("https://api.acme.dev/v1/metrics");
  return first.status === 200 ? "#2563EB" : "";
}
""",
    )
    _write(
        tmp_path,
        "backend/orders.py",
        """
\"\"\"Docstring https://api.acme.dev/v1/metrics must be ignored.\"\"\"

TIMEOUT_MS = 30000

def retry_order(order_id: str, limit: int) -> dict[str, int]:
    attempts = 0
    backoff = 30000
    while attempts < limit:
        attempts += 1
        if attempts == limit:
            return {"status": 503, "wait": backoff}
    return {"status": 200, "wait": 30000}
""",
    )
    _write(
        tmp_path,
        "backend/invoices.py",
        """
def retry_invoice(invoice_id: str, max_tries: int) -> dict[str, int]:
    tries = 0
    delay = 30000
    while tries < max_tries:
        tries += 1
        if tries == max_tries:
            return {"status": 503, "wait": delay}
    return {"status": 200, "wait": 30000}
""",
    )
    # Test file must be ignored by default
    _write(
        tmp_path,
        "tests/test_ignored.py",
        """
def test_noise():
    assert 30000 == 30000
""",
    )

    report = scan_directory(tmp_path, ScanOptions(top=10))
    assert all("test_ignored.py" not in o.file for c in report.constants for o in c.occurrences)

    # TSX component clone + Python helper clone both detected
    clone_langs = {(c.language, c.kind) for c in report.clones}
    assert ("tsx", "ui-component") in clone_langs
    assert ("python", "function") in clone_langs

    # URL and hex color and numeric threshold detected; JS/React directives ignored
    const_vals = {c.value for c in report.constants}
    assert "https://api.acme.dev/v1/metrics" in const_vals
    assert "#2563EB" in const_vals
    assert "30000" in const_vals
    assert "use client" not in const_vals


def test_cli_json_and_fail_on_score(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(
        tmp_path,
        "a.py",
        """
def calc_a(items: list[int]) -> int:
    total = 0
    for item in items:
        if item > 2500:
            total += item * 2
        else:
            total += item
    return total
""",
    )
    _write(
        tmp_path,
        "b.py",
        """
def calc_b(values: list[int]) -> int:
    acc = 0
    for val in values:
        if val > 2500:
            acc += val * 2
        else:
            acc += val
    return acc
""",
    )

    code_ok = main(["scan", str(tmp_path), "--json", "--top", "3"])
    assert code_ok == 0
    out = json.loads(capsys.readouterr().out)
    assert out["tool"] == "drylens"
    assert out["filesScanned"] == 2
    assert len(out["topRefactors"]) >= 1

    code_fail = main(["scan", str(tmp_path), "--fail-on-score", "1.0"])
    assert code_fail == 1
    capsys.readouterr()

    code_err = main(["scan", str(tmp_path / "does-not-exist")])
    assert code_err == 2


def test_mcp_server_protocol_and_tools(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "a.ts",
        """
export function parseA(input: string): string[] {
  const trimmed = input.trim();
  if (!trimmed) {
    return [];
  }
  const parts = trimmed.split(",");
  return parts.map((p) => p.trim()).filter((p) => p.length > 0);
}
""",
    )
    _write(
        tmp_path,
        "b.ts",
        """
export function parseB(raw: string): string[] {
  const clean = raw.trim();
  if (!clean) {
    return [];
  }
  const items = clean.split(",");
  return items.map((x) => x.trim()).filter((x) => x.length > 0);
}
""",
    )

    init_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "drylens"

    # Notifications return None
    assert (
        handle_jsonrpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    )

    # Full stdio loop test
    requests = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "drylens_top_refactors",
                        "arguments": {"path": str(tmp_path), "top": 5},
                    },
                }
            ),
        ]
    ) + "\n"
    out_buf = io.StringIO()
    exit_code = serve_stdio(io.StringIO(requests), out_buf)
    assert exit_code == 0

    lines = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    assert len(lines) == 2
    tool_names = [t["name"] for t in lines[0]["result"]["tools"]]
    assert tool_names == [
        "drylens_top_refactors",
        "drylens_scan_constants",
        "drylens_scan_clones",
        "drylens_diff",
        "drylens_clone_drift",
    ]

    payload = json.loads(lines[1]["result"]["content"][0]["text"])
    assert payload["filesScanned"] == 2
    assert len(payload["topRefactors"]) == 1
    assert payload["topRefactors"][0]["category"] == "function"


def test_nested_clone_suppression_and_near_clone_detection(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "a.py",
        """
def outer_a(items: list[int]) -> list[int]:
    def inner_a(x: int) -> int:
        if x > 500:
            return x * 2 + 12
        if x < 0:
            return 0
        return x + 12

    out = []
    for item in items:
        out.append(inner_a(item))
    return out
""",
    )
    _write(
        tmp_path,
        "b.py",
        """
def outer_b(nums: list[int]) -> list[int]:
    def inner_b(y: int) -> int:
        if y > 500:
            return y * 2 + 12
        if y < 0:
            return 0
        return y + 12

    res = []
    for num in nums:
        res.append(inner_b(num))
    return res
""",
    )

    report = scan_directory(tmp_path, ScanOptions(languages=("python",), top=5))
    # Only the enclosing outer_a/outer_b clone should be reported; inner_a/inner_b suppressed!
    assert len(report.clones) == 1
    assert {o.symbol for o in report.clones[0].occurrences} == {"outer_a", "outer_b"}

