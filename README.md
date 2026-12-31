# DryLens

**Multi-language Tree-sitter AST Refactor Radar & Pull Request Clone-Drift Detector for Swift, Kotlin, TypeScript/TSX, and Python.**

AI-assisted coding moves fast, and copy-paste drift piles up quietly across mobile and web codebases: repeated hex colors, hardcoded spacing (`16.dp`, `.padding(16)`), duplicated SwiftUI views, cloned Jetpack Compose `@Composable`s, and bug fixes applied to only **1 of 4** structural clones while the other 3 stay stale.

DryLens parses your repo with native C-speed **Tree-sitter** grammars — via CLI, GitHub Actions (Markdown summary + SARIF 2.1.0), or a zero-dependency **stdio MCP server** for Claude Code, Codex, Cursor, and Antigravity.

## What It Catches

1. **Pull Request Clone Drift / Fix-Propagation Warnings (`drylens diff`):**
   - Compares `base` and `head` (or working tree) read-only via `git cat-file --batch` without touching your checkout
   - Flags when a PR edits a guard or bug fix in **1 of N** structural clones while sibling copies in other files stay untouched — showing the exact `+`/`-` lines and potentially stale siblings
   - Separates pre-existing debt from **new or expanded** clones introduced in the PR
   - Stays quiet on comment-only edits, consistent multi-copy updates, and extracted/deleted duplicates
2. **Structural AST Clones (Type-1 exact, Type-2 alpha-renamed, Type-3 near):**
   - SwiftUI `View` structs, Jetpack Compose `@Composable` functions, React TSX components, and TS/Python/Swift/Kotlin functions
   - Preserves UI tags and modifier chains (`VStack` + `.padding`, `Column` + `Modifier.padding`) while normalizing local variable renames
   - Suppresses redundant inner sub-clones when an enclosing component is already flagged
3. **Extractable Magic Constants & Design-Token Drift:**
   - Hex/RGB colors (`#1E293B`, `0xFF1E293B`), layout dimensions (`16.dp`, `.padding(16)`, `12px`), API URLs/paths, numeric thresholds, and repeated config tokens
   - Automatically skips `import`/`package` lines, type annotations, `const val` / `static let` / `ALL_CAPS` constant definitions, docstrings, interpolated strings, log calls, trivial numbers (`0`, `1`, `2`, `100`), and test directories by default

## Quick Start

```bash
# Install from PyPI (or directly from GitHub: pip install git+https://github.com/GTUTETTY/drylens.git)
pip install drylens

# 1. Pull Request Radar: catch clone drift & new duplication vs origin/main
drylens diff --base origin/main --head HEAD

# 2. Check current uncommitted working-tree changes against HEAD
drylens diff --base HEAD

# 3. GitHub Actions Job Summary or SARIF 2.1.0 output
drylens diff --base origin/main --head HEAD --format markdown >> "$GITHUB_STEP_SUMMARY"
drylens diff --base origin/main --head HEAD --sarif > drylens.sarif

# 4. Gate CI on high-severity clone drift or newly introduced clones
drylens diff --base origin/main --head HEAD --fail-on-drift --fail-on-new-clones

# 5. Full repo scan: rank top 5 highest-leverage DRY refactors
drylens scan . --top 5
```

## Drop-In GitHub Action

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
- uses: GTUTETTY/drylens@v0.1.1
  with:
    fail-on-drift: high
```

See [docs/github-action.md](docs/github-action.md) for SARIF upload and Code Scanning setup, and [docs/benchmarks.md](docs/benchmarks.md) for measured performance and false-positive audits across 1,200+ real OSS files.

## Example `drylens diff` Output

```text
DryLens v0.1.0 - Pull Request Analysis (origin/main..HEAD)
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

## MCP Server Mode (Claude Code / Codex / Cursor / Antigravity)

Run DryLens as a zero-dependency JSON-RPC 2.0 stdio MCP server:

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

Exposed tools (bounded output so agents never overflow context):
- `drylens_diff` — Full PR diff analysis (clone drift + new/expanded clones + new constants)
- `drylens_clone_drift` — Focused fix-propagation warnings for a git diff
- `drylens_top_refactors` — Top N cross-category refactor recommendations
- `drylens_scan_constants` — Ranked magic constants & design tokens
- `drylens_scan_clones` — Ranked structural UI component & function clones

## Supported Languages

| Language | Extensions | UI Component Detection |
|---|---|---|
| TypeScript / TSX | `.ts`, `.mts`, `.cts`, `.tsx` | Functions returning JSX elements |
| Python | `.py` | Functions & helpers |
| Swift / SwiftUI | `.swift` | `struct ... : View` / `var body: some View` |
| Kotlin / Compose | `.kt`, `.kts` | `@Composable fun ...` |

## Limitations

- Clone drift warnings highlight structural siblings that diverged in a PR; similar code does not always require identical behavior, so findings are framed as review prompts rather than guaranteed bugs.
- Type-3 near-clone detection uses bounded AST shingle comparison within each `(language, kind)` bucket; it is designed for fast, high-precision triage rather than exhaustive semantic equivalence proving.
- Constant extraction intentionally ignores short strings (`< 5` chars) and small single-digit integers outside UI layout contexts to prevent lint fatigue.
