# Changelog

All notable changes to `drylens` are documented here.

## [0.1.0] - 2026-12-30

### Added
- Multi-language native Tree-sitter scanner covering TypeScript/TSX, Python, Swift/SwiftUI, and Kotlin/Compose.
- Type-1 (exact), Type-2 (alpha-renamed), and Type-3 (near) structural AST clone detector with nested sub-clone suppression.
- Extractable magic-constant & design-token detector (`#hex` / `0xFF` colors, `.dp`/`.padding` dimensions, URLs, numeric thresholds) with constant-declaration, import, type, docstring, interpolation, and test-directory exclusions.
- Cross-category Top-N refactor ranker with balanced clone/constant quota (`drylens scan`).
- Pull request diff and **Clone Drift / Fix-Propagation Warning** engine (`drylens diff`) using read-only batched Git object inspection (`git cat-file --batch`) and AST parse caching for unchanged files.
- Terminal, JSON, GitHub Actions Job Summary (`--format markdown`), and SARIF 2.1.0 (`--sarif`) output formats, plus `--fail-on-drift` and `--fail-on-new-clones` CI gates.
- Zero-dependency JSON-RPC 2.0 stdio MCP server (`drylens mcp`) exposing `drylens_top_refactors`, `drylens_scan_constants`, `drylens_scan_clones`, `drylens_diff`, and `drylens_clone_drift`.
