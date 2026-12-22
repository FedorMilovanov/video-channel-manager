# Pillow 13.0.0 (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`) — Residual Risk & Removal Runbook

Date: `2026-12-22` (UTC)
Vulnerability status: **UNFIXED / OPEN upstream** — the CI exception in `#1392` does **not** fix this vulnerability.

## Current `main` State (Do Not Duplicate `#1392` or `#1395`)

- **`PR #1392`** (`39ece698`, merged `2026-12-22T08:51:07Z`) already added the scoped exception in `.github/workflows/ci.yml`:
  `pip-audit -r requirements/milovi-photo-publisher.txt --ignore-vuln CVE-2026-137940 --desc on`.
- **`PR #1395`** (`5800fa0c`, merged `2026-12-22T11:29:19Z`) upgraded `test_ci_pip_audit_exception_is_narrowly_scoped_to_unused_pillow_imagemath` in `tests/test_wave16_ci_runtime_hygiene.py` to enforce both the exact three `pip-audit` commands and an AST allowlist (`ALLOWED_PIL_MODULES = {"Image", "ImageDraw", "ImageFont", "ImageOps"}`, no `ImageMath` string/attribute/import) across `src/` and `scripts/`.
- The separate AST test originally proposed in `#1391` duplicated that coverage and was dropped to keep `#1391` strictly complementary (documentation only).
- This PR does **not** modify `.github/workflows/ci.yml` or re-add any `--ignore-vuln` flag.

## Upstream Status (Verified `2026-12-22`)

- Advisory: **`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`** — CWE-190 / SIGFPE in `PIL.ImageMath` integer `DIV_I` / `MOD_I` (`INT32_MIN / -1`, `INT32_MIN % -1`) on signed 32-bit mode-`I` TIFF pixels (`src/_imagingmath.c:86,89,125-126`).
- PyPI status: `Pillow` latest published version is **`13.0.0`** (`2026-10-16`), **`fixed_in: []`**.
- Upstream code fix merged on `python-pillow/Pillow`: PR **`#10641`** / commit **`f1d7ae17`** (`2026-11-27`).
- Next milestone observed upstream: **`python-pillow/Pillow#10276`** targets `Pillow 13.1.0` for `2027-01-02`. **Treat that date as an unguaranteed upstream target, not a commitment** — a release can slip or be superseded by a patch release (`13.0.x`).

## Why No Immediate Lock Change Was Made

- **Upgrade on PyPI**: impossible right now (`latest=13.0.0`, `fixed_in: []`).
- **Downgrade to `Pillow 12.3.0`**: strictly worse — `12.3.0` is also affected by `GHSA-rr9w-vmjp-9cg9` and reintroduces dozens of advisories fixed in `13.0.0`.
- **Source build from `f1d7ae17`**: incompatible with `--only-binary=:all:` and SHA-256 wheel pinning in `requirements/milovi-photo-publisher.txt` and `.github/workflows/milovi-telegram-feed-quality.yml`.

## Residual Risk

- Absence of `ImageMath` imports/attributes/strings in our `src/` and `scripts/` **does NOT prove absence of all indirect or transitive execution paths** — for example:
  - internal callers inside `Pillow` or other installed packages,
  - dynamic imports or constructed module names,
  - future changes outside `src/` and `scripts/` (e.g. ad-hoc tooling or notebooks),
  - other TIFF/mode-`I` edge cases outside our direct `PIL` call sites.
- While `--ignore-vuln CVE-2026-137940` remains active, **CI will not alert on `CVE-2026-137940`** in `requirements/milovi-photo-publisher.txt` (though `pip-audit --skip-editable` and all other advisories remain active).
- Treat the vulnerability as **mitigated only by non-direct-use exposure assumption**, never as fixed.

## Concrete Upgrade & Exception-Removal Plan

Execute these steps atomically as soon as PyPI publishes a `Pillow` release whose `GHSA-rr9w-vmjp-9cg9` / `CVE-2026-137940` entry lists it in `fixed_in` (do **not** rely solely on a version number or calendar date):

1. **Confirm the fix on PyPI / OSV**:
   - Check `https://pypi.org/pypi/Pillow/json` (`vulnerabilities` no longer lists `GHSA-rr9w-vmjp-9cg9` against the target version, and/or OSV marks the version fixed).
   - Confirm a wheel matching `Ubuntu 24.04 x86-64 + CPython 3.11` (`cp311-manylinux`) exists.
2. **Update the hash-locked runtime atomically**:
   - Bump `Pillow==<patched-version>` and its exact wheel `--hash=sha256:...` in `requirements/milovi-photo-publisher.txt`.
   - Keep `--require-hashes` and `--only-binary=:all:` intact.
   - Verify `pyproject.toml` (`"Pillow>=13,<14"`) admits the new version (adjust only if the fix lands in a new major release).
3. **Remove the temporary CI exception in the same PR**:
   - In `.github/workflows/ci.yml`, restore:
     `pip-audit -r requirements/milovi-photo-publisher.txt --desc on`
     and remove the 2-line `CVE-2026-137940` comment above it.
   - In `tests/test_wave16_ci_runtime_hygiene.py`, update `test_ci_pip_audit_exception_is_narrowly_scoped_to_unused_pillow_imagemath` (or replace it with a strict check confirming **no** `--ignore-vuln` flag remains in `ci.yml`).
   - Update this document's status line with the patched version and merge commit (or delete it once closed out).
4. **Verify before merging**:
   - Confirm `CI` `quality (3.11)` runs `pip-audit -r requirements/milovi-photo-publisher.txt --desc on` with **zero** `--ignore-vuln` flags and exits `0`.
   - Confirm `Pillow runtime compatibility` and `Milovi Telegram feed quality` pass on the new locked wheel.
   - Confirm `lordchrist-historical-media-materialize.yml` still parses the new `Pillow==...` pin from `requirements/milovi-photo-publisher.txt`.
   - Confirm `main` post-merge push workflows are all `SUCCESS` (especially `CI` `quality (3.11)`).
5. **Fallback if no fix ships promptly**:
   - Re-review upstream status on `python-pillow/Pillow#10276` and PyPI after `2027-01-02`; if delayed further, re-evaluate whether to keep the scoped exception, tighten image-format allowlists (e.g. reject TIFF input explicitly before `Image.open`), or isolate Pillow processing.
