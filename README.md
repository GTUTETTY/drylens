# DryLens

**One command to rank the highest-leverage DRY refactors across Swift, Kotlin, TypeScript/TSX, and Python.**

AI-assisted coding moves fast, and copy-paste drift piles up quietly across mobile and web codebases: repeated hex colors, hardcoded spacing (`16.dp`, `.padding(16)`), duplicated SwiftUI views, cloned Jetpack Compose `@Composable`s, and copy-pasted React/Python helpers.

DryLens parses your repo with native C-speed **Tree-sitter** grammars and outputs the **Top N refactors worth doing right now** — via CLI or as a **stdio MCP server** for Claude Code, Codex, Cursor, and Antigravity.

## What It Catches (and What It Ignores)

- **Structural AST Clones (Type-1 exact, Type-2 alpha-renamed, Type-3 near):**
  - SwiftUI `View` structs, Jetpack Compose `@Composable` functions, React TSX components, and TS/Python/Swift/Kotlin functions
  - Preserves UI tags and modifier chains (`VStack` + `.padding`, `Column` + `Modifier.padding`) while normalizing local variable renames
  - Suppresses redundant inner sub-clones when an enclosing component is already flagged
- **Extractable Magic Constants & Design-Token Drift:**
  - Hex/RGB colors (`#1E293B`, `0xFF1E293B`), layout dimensions (`16.dp`, `.padding(16)`, `12px`), API URLs/paths, numeric thresholds, and repeated config tokens
  - Automatically skips `import`/`package` lines, type annotations, `const val` / `static let` / `ALL_CAPS` constant definitions, docstrings, interpolated strings, log calls, trivial numbers (`0`, `1`, `2`, `100`), and test directories by default

## Quick Start

```bash
pip install -e .

# Rank the top 5 refactors across Swift, Kotlin, TS/TSX, and Python
drylens scan . --top 5

# Filter languages or emit JSON for tooling
drylens scan . --lang swift,kt --top 10 --json

# Fail CI if duplication impact exceeds a threshold
drylens scan . --fail-on-score 40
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

- Type-3 near-clone detection uses bounded AST shingle comparison within each `(language, kind)` bucket; it is designed for fast, high-precision triage rather than exhaustive semantic equivalence proving.
- Constant extraction intentionally ignores short strings (`< 5` chars) and small single-digit integers outside UI layout contexts to prevent lint fatigue.
