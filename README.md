# drylens

Tree-sitter CLI, GitHub Action, and stdio MCP server for finding PR clone drift, structural duplicates, and repeated magic literals across TypeScript/TSX, Python, Swift/SwiftUI, and Kotlin/Compose.

`drylens diff` compares a git base ref against HEAD (or the working tree) without modifying your checkout. Its main job is catching partial bug fixes: when a PR edits a guard or boundary condition in one copy of a structural clone while leaving sibling copies untouched.

## Install

```bash
pip install drylens
```

Or install straight from GitHub:

```bash
pip install git+https://github.com/GTUTETTY/drylens.git
```

Requires Python 3.10+.

## Pull request diff (clone drift)

```bash
# Compare HEAD against origin/main
drylens diff --base origin/main --head HEAD

# Check uncommitted local changes against HEAD
drylens diff --base HEAD

# Emit Markdown for GitHub Actions job summary or SARIF 2.1.0
drylens diff --base origin/main --head HEAD --format markdown >> "$GITHUB_STEP_SUMMARY"
drylens diff --base origin/main --head HEAD --sarif > drylens.sarif

# Exit 1 in CI on high-severity clone drift or newly added clones
drylens diff --base origin/main --head HEAD --fail-on-drift high --fail-on-new-clones
```

Example output when `.disabled(isProcessing)` is added to one of three identical SwiftUI views:

```text
DryLens v0.1.1 - Pull Request Analysis (origin/main..HEAD)
Changed files: 1 | Analyzed in 14.2ms

Existing duplication groups : 1
New/expanded clone groups   : 0
Clone drift warnings        : 1 (1 high)
New/grown magic constants   : 0

FIX PROPAGATION / CLONE DRIFT WARNINGS
--------------------------------------------------------------------
[HIGH] CheckoutView changed in 1 of 3 structural clones (base 100% swift ui-component match)
  Changed: ios/CheckoutView.swift:3-20 (CheckoutView)
    + .disabled(isProcessing)
  Potentially stale sibling clones:
    * ios/ExpressCheckoutView.swift:3-19 (ExpressCheckoutView)
    * ios/SubscriptionView.swift:3-19 (SubscriptionView)
  Suggested action: Review 2 unchanged sibling clone(s) for a possible missing fix or guard, or extract a shared ui-component.
```

How `drylens diff` avoids noisy CI failures:
- Reads base blobs via `git cat-file --batch` and reuses parsed ASTs for unchanged files.
- Preserves UI tags/modifiers and operators (`<`, `<=`, `&&`, `||`, `not`) during alpha-renaming so one-character boundary fixes are caught while comment and formatting edits stay quiet.
- Ignores pre-existing untouched clone groups, converging edits (where a sibling is updated to match the original), deleted duplicates, and renamed files.

## GitHub Action

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
- uses: GTUTETTY/drylens@v0.1.1
  with:
    fail-on-drift: high
```

See [docs/github-action.md](docs/github-action.md) for SARIF upload to GitHub Code Scanning.

## Full repository scan

```bash
# Rank top 5 clones and repeated constants
drylens scan . --top 5

# Filter by language or emit JSON
drylens scan . --lang swift,kt --top 10 --json

# Gate CI on impact score
drylens scan . --fail-on-score 40
```

Constant extraction skips imports, package headers, type annotations, `const val` / `static let` / `ALL_CAPS` definitions, docstrings, interpolated strings, log calls, JS/React directives (`"use client"`, `"use server"`), trivial numbers, and test paths by default.

## MCP server

DryLens includes a stdio JSON-RPC 2.0 MCP server with no extra dependencies:

```json
{
  "mcpServers": {
    "drylens": {
      "command": "drylens",
      "args": ["mcp"]
    }
  }
}
```

Tools:
- `drylens_diff`: PR diff summary (clone drift, new/expanded clones, new constants).
- `drylens_clone_drift`: clone drift warnings only.
- `drylens_top_refactors`: top N clones and repeated constants across a directory.
- `drylens_scan_constants`: repeated colors, dimensions, URLs, and thresholds.
- `drylens_scan_clones`: exact, alpha-renamed, and near structural clones.

## Supported languages

| Language | Extensions | UI component nodes |
|---|---|---|
| TypeScript / TSX | `.ts`, `.mts`, `.cts`, `.tsx` | Functions returning JSX |
| Python | `.py` | Functions and methods |
| Swift / SwiftUI | `.swift` | `struct ... : View` / `var body: some View` |
| Kotlin / Compose | `.kt`, `.kts` | `@Composable fun ...` |

## Benchmarks

Tested on four real repositories (1,267 files total): `drylens diff` runs in ~2-3s per PR on ~500-file repos with 0 false-positive clone drift warnings across recent 5-to-25 commit ranges. Full measurements and the local benchmark script (`python bench/run_bench.py`) are in [docs/benchmarks.md](docs/benchmarks.md).

## Notes

- Two structurally similar functions do not always need identical behavior. Clone drift warnings are review prompts, not proof of a bug.
- Type-3 near-clone matching uses bounded AST shingle comparison within each `(language, kind)` bucket to keep runtime predictable on large repos.
