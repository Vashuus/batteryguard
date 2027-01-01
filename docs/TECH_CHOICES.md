# Why these technologies?

This document explains the actual technical choices behind Energy Guardian, and why each one fits this project. No roadmap items — only what the code uses today.

---

## GTK 4 + libadwaita (UI)

**Used in:** `src/guardia_energia/app.py`

- Native Linux desktop look and feel, including automatic light/dark theme support (the app deliberately does not force a theme).
- `Adw.ApplicationWindow`, `Adw.ToolbarView`, `Adw.HeaderBar`, `Adw.PreferencesGroup`, `Adw.SwitchRow`, `Adw.ExpanderRow`, `Adw.ToastOverlay`, `Adw.MessageDialog` and `Adw.Clamp` provide polished widgets without shipping a custom widget toolkit.
- Works on both Wayland and X11 (the Flatpak manifest enables both sockets).
- Small custom CSS (`_css()`) is only used for custom metric typography, health badges and status colors.

**Trade-off:** GTK 4 and libadwaita must be present on the host (or bundled, as the AppImage does). That is fine for a Linux-native system tool.

---

## Python 3 + PyGObject (`gi`)

**Used in:** every Python module

- Python keeps the data-collection logic short and readable (`core/` is ~1000 lines total).
- `gi` gives direct access to GLib/Gio (`Gio.DBusConnection`, `Gio.DBusProxy`, `GLib.timeout_add_seconds`, `GLib.idle_add`, `GLib.Thread`) without compiling C code.
- Python >= 3.10 is required for modern type-hint syntax used in the codebase.

**Why not GJS / Rust / C?** The app is mostly I/O orchestration (D-Bus, sysfs, `/proc`, a privileged helper) plus UI state. Python keeps iteration cheap while GTK/Gio still run natively.

---

## Direct D-Bus via Gio (no UPowerGlib typelib)

**Used in:** `core/battery.py`, `core/power.py`

- UPower is queried directly on the **system bus** (`org.freedesktop.UPower`) using `Gio.bus_get_sync` + `call_sync` on `org.freedesktop.DBus.Properties`.
- Power profiles are read via `net.hadess.PowerProfiles` (with an `org.freedesktop.UPower.PowerProfiles` alias check) using `Gio.DBusProxy` and `Properties.GetAll` on every poll, so external profile changes are reflected.
- **Why direct D-Bus?** The `UPowerGlib` typelib is not installed on every distro, while Gio/GDBus is always present with GTK. It also makes the Flatpak permissions explicit (`--socket=system-bus`, `--system-talk-name=...`).

---

## UPower first, sysfs fallback

**Used in:** `core/battery.py`

- UPower is the portable, normalized source: energy in Wh, percentage, state, cycles, voltage, time-to-empty/full, charge thresholds.
- `/sys/class/power_supply` is used in two ways:
 1. **Enrichment** of UPower devices (sysfs thresholds, `cycle_count`, `health`, `energy_full_design`, `current_now`/`power_now` when UPower values are missing).
 2. **Standalone fallback** (`_sysfs_snapshot`) when UPower is unavailable or returns no devices: reads `type`, `present`, `status`, `energy_*` (µWh), `charge_*` (µAh), `voltage_now` (µV), `power_now` (µW), `current_now` (µA), `cycle_count`, `technology` and charge-control thresholds, converting them into the same `DeviceInfo` / `SystemSnapshot` structures.
- Keeping a single data model means the UI does not care where the numbers came from.

---

## power-profiles-daemon

**Used in:** `core/power.py`, `app.py` profile selector

- Standard freedesktop-style D-Bus API for `performance` / `balanced` / `power-saver`, with `PerformanceDegraded` reason reporting.
- Optional by design: if the service is missing (common on some laptops/distros), the dropdown is simply disabled with a localized notice instead of failing.

---

## `psutil` for the process list

**Used in:** `core/processes.py`

- Cross-platform, well-maintained way to enumerate PIDs, names, CPU percentages and send `terminate()` / `kill()`.
- There is **no per-process energy counter in user-space Linux**, so the app computes an explicit best-effort estimate:

 ```text
 W_process ≈ (CPU_process / CPU_total) × W_system_discharge
 ```

- The estimate uses the battery discharge rate as `W_system_discharge` and is clearly labeled as an estimate in the UI.
- Availability is checked at startup (`reason_code`: `ok`, `no_psutil`, `flatpak`, `no_pids`, `no_permission`, `other`). Inside the Flatpak sandbox the host `/proc` is not visible, so the feature is disabled with a friendly localized message rather than showing misleading sandbox-only processes.

---

## Rust helper + sudoers for Ultra Rescue

**Used in:** `helper-rs/`, `scripts/ultra-ahorro-helper.sh`, `scripts/ultra-ahorro.sudoers`, `core/ultra.py`

- Real power tweaks (writing `/sys/devices/system/cpu/...`, `/sys/class/backlight/...`, `rfkill`, `powerprofilesctl`) require root. Running the whole GUI as root would be bad practice, so the app stays unprivileged and calls a small, auditable root helper.
- Rust gives the privileged helper typed command parsing and structured state without shell evaluation. The installer consumes a user-built binary; it never runs Cargo as root.
- The helper stores versioned state (`/var/lib/guardia-energia/rescate.state`) atomically, validates saved sysfs identifiers, and retains state if restoration fails. Legacy Bash state is parsed as plain key/value data, never sourced.
- `status` does **not** require root. Sudoers permits only explicit `on` and `off` operations, rather than arbitrary helper arguments.
- Desktop applications are not stopped: prior running/suspended state is not consistently observable or reversible across desktop environments.
- `core/ultra.py` exposes a small `UltraStatus(available, active, message, detail, error_code)` contract so the UI can show localized errors without parsing English text.
- In Flatpak, `flatpak-spawn --host` bridges to the host helper (permission granted in the manifest).

---

## Custom i18n catalogs instead of gettext

**Used in:** `src/guardia_energia/i18n/`

- English (default), Spanish and Chinese are simple Python dicts with 167 keys each, checked for exact key and placeholder parity by the test suite.
- `GUARDIA_LANG` / `ENERGY_GUARDIAN_LANG` override, then system locale detection, then English fallback.
- `t(key, **kwargs)` formats placeholders and falls back safely; `status_label`, `profile_label`, `tech_label` map neutral core codes to localized strings, keeping `core/` i18n-free.
- `decimal_point()` keeps number formatting consistent with the active language (`.` for en, `,` for es/zh).

**Trade-off:** no `.po`/`.mo` tooling or translator platform integration, but zero build steps and trivial to audit. Can be migrated to gettext later if more languages are added.

---

## Packaging choices

| Format | File | Why |
| --- | --- | --- |
| **Python wheel** | `pyproject.toml` (setuptools) | Standard `pip install .`, entry point `guardia-energia`, declares `psutil` as the only Python dependency. |
| **Flatpak** | `flatpak/io.github.vashuus.GuardiaEnergia.yml` | Sandboxed distribution with explicit D-Bus permissions; builds `psutil` from a pinned source tarball and installs desktop/metainfo/icon files. |
| **AppImage** | `packaging/build-appimage.sh`, `packaging/AppRun` | Single-file test build: bundles app code, stable-ABI `psutil`, GTK4/libadwaita libraries and GI typelibs via `ldd`, while reusing host Python/PyGObject and GSettings schemas. |

---

## `unittest` for tests

**Used in:** `tests/`

- Built into Python — no extra test runner needed to validate a checkout (`PYTHONPATH=src python3 -m unittest discover -s tests -v`).
- Covers i18n parity, battery math and sysfs/UPower contracts, power-profile D-Bus mocks, Ultra Rescue status parsing and sudo behavior, process-monitor availability, and AST/symtable static checks for undefined names in `app.py` and `core/`.
