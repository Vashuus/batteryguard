# Contributing

Thanks for helping improve Energy Guardian!

## Running the checks

From the repository root:

```bash
# Unit + static tests (no external test runner required)
PYTHONPATH=src python3 -m unittest discover -s tests -v
cargo test --locked --manifest-path helper-rs/Cargo.toml
cargo fmt --check --manifest-path helper-rs/Cargo.toml

# Syntax check for shell scripts
bash -n scripts/ultra-ahorro-helper.sh packaging/build-appimage.sh packaging/AppRun

# Build a testable AppImage
bash packaging/build-appimage.sh
./dist/EnergyGuardian-x86_64.AppImage
```

## Code layout rules

- `src/guardia_energia/core/` must stay **i18n-free**: return neutral codes/values, not translated strings.
- All user-visible strings in `app.py` go through `t("key")` from `guardia_energia.i18n`.
- When adding or changing an i18n key, update **all three** catalogs (`i18n/en.py`, `i18n/es.py`, `i18n/zh.py`) with the same key set and the same `{placeholders}` — `tests/test_i18n.py` enforces this.
- Use `decimal_point()` for numbers shown in the UI.

## Releases

Tag GitHub releases as `vMAJOR.MINOR.PATCH`. Publishing a release triggers the build workflow, which attaches the AppImage, Ultra Rescue helper, and checksums.

## Before a Flathub submission

- Add real screenshots to `data/io.github.vashuus.GuardiaEnergia.metainfo.xml` (currently empty; required for Flathub).
