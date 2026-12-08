# Contributing to Portlight

Thank you for contributing to Portlight! This guide covers local development setup, testing, linting, fuzzing, architecture checks, and pull request conventions.

## Prerequisites

- **Python:** 3.11 or newer (3.11, 3.12, and 3.13 supported)
- **uv:** for locked Python dependency management (`uv.lock`)
- **Node.js:** 22+ (for `atlas` repository boundary verification, the npm launcher test in `test/`, and the Starlight docs site in `site/`)

## Development Setup

Clone the repository and install all locked dependencies (including TUI, print-and-play, and dev tools):

```bash
uv sync --frozen --all-extras --dev
```

## Running Tests

Run the full test suite with warnings treated as errors (matching CI):

```bash
uv run pytest -W error tests/
```

Run the npm launcher version parity test:

```bash
npm test
```

## Linting

Portlight enforces zero Ruff lint findings across `src/`, `tests/`, and `fuzz/`:

```bash
uv run ruff check src/ tests/ fuzz/
```

## Fuzzing

`fuzz/fuzz_portlight.py` provides an [Atheris](https://github.com/google/atheris) coverage-guided fuzz target exercising save slot filename sanitization, `v1`–`v12` save migrations, `WorldState` JSON deserialization, trade receipt/ledger hashing, contract board deserialization, and route validation.

- **Deterministic cross-platform corpus & mutation suite (runs in CI on every push/PR):**
  ```bash
  uv run pytest -W error tests/test_fuzz_corpus.py
  ```
- **Continuous coverage-guided fuzzing on Linux (with `atheris` installed):**
  ```bash
  python fuzz/fuzz_portlight.py -max_total_time=60
  ```

## Architecture Map (`atlas`)

Whenever files or directories are added, moved, or removed, stage the changes and regenerate the committed Atlas map before pushing:

```bash
npx --yes @dogfood-lab/atlas@1.28.0 map
npx --yes @dogfood-lab/atlas@1.28.0 check
```

## Pull Request Workflow

1. Create a focused feature or fix branch off `main`.
2. Add or update unit/regression tests for any behavioral or parser change.
3. If dependencies change in `pyproject.toml`, update `uv.lock` with `uv lock` and ensure zero known vulnerabilities exist.
4. Verify `uv run ruff check src/ tests/ fuzz/`, `uv run pytest -W error tests/`, and `npx --yes @dogfood-lab/atlas@1.28.0 check` all exit `0`.
5. Open a pull request against `main` with a clear summary of changes and verification steps.

## Security Reports

To report a security issue privately, follow [SECURITY.md](SECURITY.md) and submit via [GitHub Private Vulnerability Reporting](https://github.com/mcp-tool-shop-org/portlight/security/advisories/new).
