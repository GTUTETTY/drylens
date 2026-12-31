# GitHub Actions Integration

Drop DryLens directly into any pull-request workflow using the built-in composite action (`action.yml`):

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

      - name: Run DryLens PR Clone-Drift Radar
        id: drylens
        uses: GTUTETTY/drylens@v0.1.1
        with:
          fail-on-drift: high
          sarif-file: drylens.sarif

      - name: Upload SARIF to GitHub Code Scanning
        if: always()
        uses: github/codeql-action/upload-sarif@v3
        with:
          sarif_file: ${{ steps.drylens.outputs.sarif-file }}
```

## Notes

- `fetch-depth: 0` (or fetching `origin/${{ github.base_ref }}`) is required so Git can resolve the base ref locally without modifying your checkout.
- Start with `fail-on-drift: none` for advisory-only `$GITHUB_STEP_SUMMARY` reports, or set `fail-on-drift: high` to gate only when a structural change (such as a guard or operator fix) lands in one copy of a `>=90%` clone group while siblings stay untouched.
