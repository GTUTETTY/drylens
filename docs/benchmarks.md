# Measured Benchmarks & False-Positive Audit

All numbers below were measured directly on local checkouts (`Python 3.12.16`, `win32 x64`, `DryLens v0.1.1`) using native Tree-sitter C grammars and read-only batched Git object inspection (`git cat-file --batch` + AST parse cache for unchanged files).

Run `python bench/run_bench.py` to reproduce the synthetic 120-file multi-language benchmark locally, or `python bench/run_bench.py --repo /path/to/repo --base HEAD~5` on your own repository.

## Real Public Open-Source Repositories

| Repository (Subtree) | Files Scanned | Full `drylens scan` | `drylens diff` (`HEAD~5..HEAD`) | Changed Files | Clone Drift Alerts | False-Positive Drifts |
|---|---:|---:|---:|---:|---:|---:|
| `temporalio/sdk-typescript` (`packages/`) | 495 TS | 6.81 s | 2.37 s | 20 | 0 | 0 |
| `getsentry/sentry-python` (`sentry_sdk/`) | 203 Python | 3.85 s | 2.57 s | 13 | 0 | 0 |
| `resend/react-email` (`packages/`) | 558 TS/TSX | 8.24 s | 2.05 s | 14 | 0 | 0 |
| `GTUTETTY/retrywitness` (`src/`) | 11 TS | 0.17 s | 0.48 s (`HEAD~2`) | 7 | 0 | 0 |

Wider 25-commit diffs (`HEAD~25..HEAD`) on `getsentry/sentry-python` (26 changed files, **2.93 s**) and `resend/react-email` (63 changed files, **2.10 s**) also produced **0 false-positive clone drift warnings**.

## Why PR Diffs Stay Fast & Quiet

1. **AST parse reuse:** Files whose normalized bytes match between `base` and `head` are parsed once instead of twice, making `drylens diff` 2–4× faster than a full scan on multi-hundred-file repos.
2. **Pre-existing debt isolation:** Existing clone groups that are untouched by the PR never trigger CI failures.
3. **High-signal drift filters:**
   - Comment-only and whitespace-only edits are ignored.
   - Converging edits (bringing a diverged sibling back in line with the original) are suppressed.
   - File renames are tracked via Git + content matching so moving a file never creates false "new clone" noise.
   - One-character semantic fixes (such as `<` → `<=` or `&&` → `||`) *are* caught as high-severity drift because significant operator tokens are preserved in AST hashes.
