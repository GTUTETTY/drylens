# GitHub Actions Integration

Add DryLens to your pull-request workflow to catch **clone drift** (when a fix lands in 1 of N structural clones while siblings stay stale) and **new duplication** without failing on pre-existing debt.

```yaml
name: DryLens PR Radar

on:
  pull_request:
    branches: [main]

permissions:
  contents: read
  security-events: write

jobs:
  drylens:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install DryLens
        run: pip install git+https://github.com/GTUTETTY/drylens.git

      - name: Post DryLens summary to Job Summary
        run: |
          drylens diff . \
            --base "origin/${{ github.base_ref }}" \
            --head HEAD \
            --format markdown >> "$GITHUB_STEP_SUMMARY"

      - name: Generate SARIF for GitHub Code Scanning
        run: |
          drylens diff . \
            --base "origin/${{ github.base_ref }}" \
            --head HEAD \
            --sarif > drylens.sarif

      - name: Upload SARIF
        uses: github/codeql-action/upload-sarif@v3
        with:
          sarif_file: drylens.sarif

      - name: Gate on high-severity clone drift
        run: |
          drylens diff . \
            --base "origin/${{ github.base_ref }}" \
            --head HEAD \
            --fail-on-drift high
```

## Notes

- `fetch-depth: 0` (or at least fetching `origin/${{ github.base_ref }}`) is required so Git can resolve the base ref locally without modifying your checkout.
- Start with `--fail-on-drift high` (warnings only when a structural change lands in one member of a `>=90%` clone group while siblings remain untouched), or omit `--fail-on-drift` to run advisory-only in `$GITHUB_STEP_SUMMARY`.
