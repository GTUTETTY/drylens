# Changelog

All notable changes to `drylens` are documented here.

## [0.1.1] - 2026-12-31

### Fixed
- **Operator-change clone drift detection:** Preserve meaningful unnamed operator and logical tokens (`<`, `<=`, `>`, `>=`, `==`, `!=`, `&&`, `||`, `and`, `or`, `not`, arithmetic, control-flow keywords) in AST hashing so one-character bug fixes like `<` -> `<=` in one copy of a clone trigger high-severity clone drift warnings.
- **File renames & duplicate same-file units:** Track Git and content-matched file renames across diffs so renaming a file does not report existing clones as brand new and sibling fixes still report drift against the renamed file; use one-to-one unit matching so deleted duplicates never alias surviving siblings and same-name methods in different classes match cleanly.
- **Converging clone edits:** Suppress false clone drift warnings when a PR edits a diverged sibling so it converges to match the unchanged copy.
- **SARIF 2.1.0 compliance & CRLF stability:** Percent-encode artifact URIs for spaces/special characters (`#`, `%`), include `ruleIndex` on all results, normalize CRLF/LF comparisons, and prevent `max_files` truncation asymmetry from marking unchanged files as modified.
- **MCP server & Git snapshot hardening:** Validate non-object JSON-RPC `params` (`-32602`) and argument types without crashing the stdio loop; validate SHA headers and exact byte lengths in `git cat-file --batch`.
- **Tree-sitter compatibility:** Raise minimum dependency to `tree-sitter>=0.24.0` to match ABI v15 grammars (`tree-sitter-python`, `tree-sitter-swift`, `tree-sitter-kotlin`).

### Added
- Drop-in composite GitHub Action (`action.yml`, `uses: GTUTETTY/drylens@v0.1.1`) supporting `$GITHUB_STEP_SUMMARY`, SARIF output, and drift/clone CI gates.

## [0.1.0] - 2026-12-30

### Added
- Multi-language native Tree-sitter scanner covering TypeScript/TSX, Python, Swift/SwiftUI, and Kotlin/Compose.
- Type-1 (exact), Type-2 (alpha-renamed), and Type-3 (near) structural AST clone detector with nested sub-clone suppression.
- Extractable magic-constant & design-token detector (`#hex` / `0xFF` colors, `.dp`/`.padding` dimensions, URLs, numeric thresholds) with constant-declaration, import, type, docstring, interpolation, and test-directory exclusions.
- Cross-category Top-N refactor ranker with balanced clone/constant quota (`drylens scan`).
- Pull request diff and **Clone Drift / Fix-Propagation Warning** engine (`drylens diff`) using read-only batched Git object inspection (`git cat-file --batch`) and AST parse caching for unchanged files.
- Terminal, JSON, GitHub Actions Job Summary (`--format markdown`), and SARIF 2.1.0 (`--sarif`) output formats, plus `--fail-on-drift` and `--fail-on-new-clones` CI gates.
- Zero-dependency JSON-RPC 2.0 stdio MCP server (`drylens mcp`) exposing `drylens_top_refactors`, `drylens_scan_constants`, `drylens_scan_clones`, `drylens_diff`, and `drylens_clone_drift`.
