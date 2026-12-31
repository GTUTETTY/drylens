"""Tests for DryLens PR diff, Clone Drift (fix-propagation warnings), SARIF, and MCP diff tools."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from drylens.cli import main
from drylens.diff import diff_git_refs
from drylens.mcp_server import handle_jsonrpc_message
from drylens.models import ScanOptions


def _git(cwd: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed:\n{proc.stderr}")


def _init_repo(path: Path) -> None:
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "DryLens Test")
    _git(path, "config", "commit.gpgsign", "false")


def _write(base: Path, rel: str, content: str) -> None:
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def test_clone_drift_detects_fix_in_one_of_three_swiftui_clones(tmp_path: Path) -> None:
    _init_repo(tmp_path)

    base_view = """import SwiftUI

struct {name}: View {{
    let title: String
    let isProcessing: Bool
    let onSubmit: () -> Void

    var body: some View {{
        VStack(alignment: .leading, spacing: 16) {{
            Text(title)
                .font(.headline)
            Button(action: onSubmit) {{
                Text("Pay Now")
                    .padding(16)
            }}
        }}
        .padding(16)
    }}
}}
"""
    _write(tmp_path, "ios/CheckoutView.swift", base_view.format(name="CheckoutView"))
    _write(tmp_path, "ios/ExpressCheckoutView.swift", base_view.format(name="ExpressCheckoutView"))
    _write(tmp_path, "ios/SubscriptionView.swift", base_view.format(name="SubscriptionView"))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "base views")

    # Developer adds `.disabled(isProcessing)` guard ONLY to CheckoutView, forgetting the 2 siblings
    patched_checkout = """import SwiftUI

struct CheckoutView: View {
    let title: String
    let isProcessing: Bool
    let onSubmit: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text(title)
                .font(.headline)
            Button(action: onSubmit) {
                Text("Pay Now")
                    .padding(16)
            }
            .disabled(isProcessing)
        }
        .padding(16)
    }
}
"""
    _write(tmp_path, "ios/CheckoutView.swift", patched_checkout)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "add disabled guard in CheckoutView")

    report = diff_git_refs(
        tmp_path,
        base="HEAD~1",
        head="HEAD",
        options=ScanOptions(languages=("swift",)),
    )

    assert report.existing_clone_groups == 1
    assert len(report.clone_drifts) == 1
    drift = report.clone_drifts[0]
    assert drift.severity == "high"
    assert drift.language == "swift"
    assert drift.kind == "ui-component"
    assert len(drift.changed_members) == 1
    assert drift.changed_members[0].symbol == "CheckoutView"
    assert any(".disabled(isProcessing)" in line for line in drift.changed_members[0].added_lines)
    assert {u.symbol for u in drift.unchanged_members} == {
        "ExpressCheckoutView",
        "SubscriptionView",
    }

    # SARIF & Markdown formats render cleanly
    sarif = report.to_sarif()
    assert sarif["version"] == "2.1.0"
    drift_results = [r for r in sarif["runs"][0]["results"] if r["ruleId"] == "drylens/clone-drift"]
    assert len(drift_results) == 1
    assert len(drift_results[0]["relatedLocations"]) == 2

    md = report.to_markdown()
    assert "CheckoutView" in md
    assert "ExpressCheckoutView" in md
    assert ".disabled(isProcessing)" in md


def test_clone_drift_stays_quiet_when_all_siblings_updated_or_comment_only(tmp_path: Path) -> None:
    _init_repo(tmp_path)

    fn_base = """def {name}(amount: int, fee: int) -> int:
    total = amount + fee
    if total > 1000:
        return total - 50
    if total > 500:
        return total - 20
    return total
"""
    _write(tmp_path, "billing/a.py", fn_base.format(name="calc_a"))
    _write(tmp_path, "billing/b.py", fn_base.format(name="calc_b"))
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "initial")

    # 1. Comment-only edit in a.py must NOT trigger clone drift
    _write(tmp_path, "billing/a.py", "# Added comment only\n" + fn_base.format(name="calc_a"))
    comment_report = diff_git_refs(
        tmp_path,
        base="HEAD",
        head=None,
        options=ScanOptions(languages=("python",)),
    )
    assert comment_report.clone_drifts == ()

    # 2. Updating BOTH copies consistently must NOT trigger clone drift
    fn_fixed = """def {name}(amount: int, fee: int) -> int:
    if amount <= 0:
        return 0
    total = amount + fee
    if total > 1000:
        return total - 50
    if total > 500:
        return total - 20
    return total
"""
    _write(tmp_path, "billing/a.py", fn_fixed.format(name="calc_a"))
    _write(tmp_path, "billing/b.py", fn_fixed.format(name="calc_b"))
    both_report = diff_git_refs(
        tmp_path,
        base="HEAD",
        head=None,
        options=ScanOptions(languages=("python",)),
    )
    assert both_report.clone_drifts == ()
    assert both_report.new_clones == ()

    # 3. Deleting one duplicate (proper extraction) must NOT trigger clone drift
    (tmp_path / "billing/b.py").unlink()
    extracted_report = diff_git_refs(
        tmp_path,
        base="HEAD",
        head=None,
        options=ScanOptions(languages=("python",)),
    )
    assert extracted_report.clone_drifts == ()


def test_new_clone_introduced_in_worktree_and_cli_fail_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init_repo(tmp_path)

    _write(
        tmp_path,
        "src/orders.ts",
        """export function normalizeOrder(raw: string): string[] {
  const trimmed = raw.trim();
  if (!trimmed) {
    return [];
  }
  const tokens = trimmed.split(",");
  return tokens.map((t) => t.trim()).filter((t) => t.length > 0);
}
""",
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "add orders")

    # Add a brand new duplicate copy in an untracked working-tree file
    _write(
        tmp_path,
        "src/invoices.ts",
        """export function normalizeInvoice(input: string): string[] {
  const clean = input.trim();
  if (!clean) {
    return [];
  }
  const parts = clean.split(",");
  return parts.map((p) => p.trim()).filter((p) => p.length > 0);
}
""",
    )

    code_json = main(["diff", str(tmp_path), "--base", "HEAD", "--json"])
    assert code_json == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["existingCloneGroups"] == 0
    assert parsed["newCloneGroups"] == 1
    assert parsed["newClones"][0]["status"] == "new"

    code_gate = main(["diff", str(tmp_path), "--base", "HEAD", "--fail-on-new-clones"])
    assert code_gate == 1
    capsys.readouterr()

    # Verify MCP drylens_diff and drylens_clone_drift tools
    mcp_resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "drylens_diff",
                "arguments": {"path": str(tmp_path), "base": "HEAD", "head": "WORKTREE"},
            },
        }
    )
    assert mcp_resp is not None
    assert mcp_resp["result"]["isError"] is False
    mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert mcp_payload["newCloneGroups"] == 1

    # Invalid ref starting with '-' is rejected cleanly by validate_git_ref with exit code 2
    code_bad_ref = main(["diff", str(tmp_path), "--base=--exec=evil"])
    assert code_bad_ref == 2
    capsys.readouterr()

    # Verify MCP drylens_clone_drift returns clean zero-drift payload when no clone drifted
    drift_mcp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "drylens_clone_drift",
                "arguments": {"path": str(tmp_path), "base": "HEAD", "head": "WORKTREE"},
            },
        }
    )
    assert drift_mcp is not None
    assert drift_mcp["result"]["isError"] is False
    drift_payload = json.loads(drift_mcp["result"]["content"][0]["text"])
    assert drift_payload["cloneDriftWarnings"] == 0


def test_adversarial_diff_edge_cases_operator_rename_converge_samefile_sarif_mcp(
    tmp_path: Path,
) -> None:
    import io

    from drylens.mcp_server import serve_stdio

    _init_repo(tmp_path)

    fn = """def calc(x: int) -> int:
    amount = x * 42
    if amount < 125:
        amount = amount + 78
    total = amount * 57
    return total + 72
"""
    _write(tmp_path, "a b#1.py", fn)
    _write(tmp_path, "s p%.py", fn.replace("calc", "refund"))
    _write(
        tmp_path,
        "same_methods.py",
        "class A:\n"
        + "\n".join("    " + line for line in fn.splitlines())
        + "\n\nclass B:\n"
        + "\n".join("    " + line for line in fn.splitlines())
        + "\n",
    )
    _write(
        tmp_path,
        "three_in_one.py",
        fn + "\n" + fn.replace("calc", "refund") + "\n" + fn.replace("calc", "invoice"),
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "base edge cases")

    # 1. Operator-only bug fix (`<` -> `<=`) MUST trigger HIGH clone drift + percent-encoded SARIF
    _write(tmp_path, "a b#1.py", fn.replace("<", "<="))
    op_report = diff_git_refs(
        tmp_path, base="HEAD", head=None, options=ScanOptions(languages=("python",))
    )
    assert len(op_report.clone_drifts) == 1
    assert op_report.clone_drifts[0].severity == "high"
    sarif = op_report.to_sarif()
    drift_res = [r for r in sarif["runs"][0]["results"] if r["ruleId"] == "drylens/clone-drift"][0]
    assert drift_res["ruleIndex"] == 0
    loc_uri = drift_res["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert loc_uri == "a%20b%231.py"
    assert (
        drift_res["relatedLocations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        == "s%20p%25.py"
    )
    _write(tmp_path, "a b#1.py", fn)

    # 2. Same-name methods in two classes + comment edit MUST NOT create false new clone
    _write(
        tmp_path,
        "same_methods.py",
        "# harmless comment\n" + (tmp_path / "same_methods.py").read_text(encoding="utf-8"),
    )
    same_name_rep = diff_git_refs(
        tmp_path, base="HEAD", head=None, options=ScanOptions(languages=("python",))
    )
    assert same_name_rep.clone_drifts == ()
    assert same_name_rep.new_clones == ()
    _git(tmp_path, "checkout", "--", "same_methods.py")

    # 3. 3-in-same-file (distinct body): delete middle & fix first -> 1 changed + 1 unchanged
    fn_three = """def compute_fee(val: int) -> int:
    tax = val * 19
    if tax > 500:
        tax = tax - 35
    net = tax + val
    return net * 2
"""
    _write(
        tmp_path,
        "three_in_one.py",
        fn_three
        + "\n"
        + fn_three.replace("compute_fee", "compute_refund")
        + "\n"
        + fn_three.replace("compute_fee", "compute_invoice"),
    )
    _git(tmp_path, "add", "three_in_one.py")
    _git(tmp_path, "commit", "-m", "distinct 3-in-one file")

    fix_three = fn_three.replace("    net =", "    if val <= 0:\n        return 0\n    net =")
    _write(
        tmp_path,
        "three_in_one.py",
        fix_three + "\n" + fn_three.replace("compute_fee", "compute_invoice"),
    )
    three_rep = diff_git_refs(
        tmp_path, base="HEAD", head=None, options=ScanOptions(languages=("python",))
    )
    assert len(three_rep.clone_drifts) == 1
    assert len(three_rep.clone_drifts[0].changed_members) == 1
    assert len(three_rep.clone_drifts[0].unchanged_members) == 1
    assert three_rep.clone_drifts[0].unchanged_members[0].symbol == "compute_invoice"
    _git(tmp_path, "checkout", "--", "three_in_one.py")

    # 4. Pure file rename (`a b#1.py` -> `renamed.py`) MUST NOT flag existing clone as NEW
    (tmp_path / "a b#1.py").rename(tmp_path / "renamed.py")
    rename_rep = diff_git_refs(
        tmp_path, base="HEAD", head=None, options=ScanOptions(languages=("python",))
    )
    assert rename_rep.clone_drifts == ()
    assert rename_rep.new_clones == ()

    # 5. Rename + fix in sibling (`s p%.py`) MUST still catch clone drift against `renamed.py`!
    fix_fn = fn.replace("    total", "    if x == 0:\n        return 0\n    total")
    _write(tmp_path, "s p%.py", fix_fn.replace("calc", "refund"))
    rename_fix_rep = diff_git_refs(
        tmp_path, base="HEAD", head=None, options=ScanOptions(languages=("python",))
    )
    assert len(rename_fix_rep.clone_drifts) == 1
    assert any(u.file == "renamed.py" for u in rename_fix_rep.clone_drifts[0].unchanged_members)
    (tmp_path / "renamed.py").unlink()
    _git(tmp_path, "checkout", "--", ".")

    # 6. Converging divergent sibling (distinct pair) to match original MUST NOT trigger drift
    fn_conv = """def score_item(n: int) -> int:
    base = n * 13
    if base > 90:
        base = base + 17
    final = base * 3
    return final + 99
"""
    _write(tmp_path, "conv_a.py", fn_conv)
    _write(tmp_path, "conv_b.py", fn_conv.replace("score_item", "score_other").replace("99", "88"))
    _git(tmp_path, "add", "conv_a.py", "conv_b.py")
    _git(tmp_path, "commit", "-m", "diverged sibling pair")
    _write(tmp_path, "conv_b.py", fn_conv.replace("score_item", "score_other"))
    converge_rep = diff_git_refs(
        tmp_path, base="HEAD", head=None, options=ScanOptions(languages=("python",))
    )
    assert converge_rep.clone_drifts == ()

    # 7. MCP malformed params (`params: [1]`) & bad argument types never crash stdio loop
    raw_in = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": [1]})
        + "\n"
        + json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "drylens_diff",
                    "arguments": {"path": str(tmp_path), "includeTests": "false"},
                },
            }
        )
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 3, "method": "ping"})
        + "\n"
    )
    out_buf = io.StringIO()
    assert serve_stdio(io.StringIO(raw_in), out_buf) == 0
    replies = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    assert len(replies) == 3
    assert replies[0]["error"]["code"] == -32602
    assert replies[1]["result"]["isError"] is True
    assert replies[2]["result"] == {}
