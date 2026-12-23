---
name: catalog-tests
description: pytest conventions for the plugins.json catalog test suite
globs: tests/**/*.py, pytest.ini, requirements-test.txt
---

# Catalog tests (`tests/`)

- Run locally with `python3 -m pytest tests/ -v --tb=short` plus
  `python3 -m ruff check tests/`; install deps from
  `requirements-test.txt` (`pytest`, `ruff`, `jsonschema`). Config lives in
  `pytest.ini` (`testpaths = tests`, `test_*.py`, `Test*` classes, `test_*` functions).
- CI runs the same suite in the `pytest` job of
  `.github/workflows/validate-catalog.yml` bare — `python -m pytest tests/ -v
  --tb=short`, no coverage flags: the old `--cov` leg collected nothing and was
  removed rather than pointed (review phlix-plugins-026), and the coverage pins
  (pytest-cov, coverage) left `requirements-test.txt` with it (S-plugins-025).
  The job also lints with `python -m ruff check tests/` (ruff is pinned in the
  same closure), so run both legs locally before pushing.
- Load catalog data through the fixtures in `tests/conftest.py` — `repo_root`,
  `plugins_json`, `schema_json`, `catalog`, `plugins` — never re-open
  `plugins.json` / `plugins.schema.json` inline.
- Group assertions into `Test*` classes by invariant (schema, sort order, name,
  repo, ref, sha, version, required fields) and include the offending plugin
  name in every assert message.
- Invariants the suite must keep enforcing, matching the CI `jq` gate:
  canonical order `[name, dev-last, version]`, unique `(name, version)` pairs,
  `ref` 40-char lowercase hex, `artifactSha256` 64-char lowercase hex, `version`
  either semver or the literal `"dev"`, and `dev` entries always `verified: false`.
- Curation checks are scoped per field: `summary` is required on every non-dev
  release entry (`test_release_entries_have_summary` — a null summary renders a
  permanently blank catalog card; dev rows have no card surface and stay
  exempt), while `description` and `tags` apply only to entries with
  `verified: true` — auto-discovered entries start un-verified and un-curated
  for those two.
