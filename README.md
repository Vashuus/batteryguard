<div align="center">

# Energy Guardian

Battery & power monitor for Linux laptops

[![Python](https://img.shields.io/badge/Python-%3E%3D3.10-3776AB?logo=python&logoColor=white)](#compatibility)
[![GTK](https://img.shields.io/badge/GTK-4%20%2B%20libadwaita-3584E4?logo=gnome&logoColor=white)](#compatibility)
[![Linux](https://img.shields.io/badge/Linux-x86_64-orange?logo=linux&logoColor=white)](#compatibility)
[![i18n](https://img.shields.io/badge/Languages-EN%20%7C%20ES%20%7C%20ZH-2EC27E)](#languages)
[![Status](https://img.shields.io/badge/Version-0.1.0-E5A50A)](#version-status)

*Guardia de Energía · 能量卫士*

</div>

---

## What it does

Energy Guardian is a **small, local GTK4/libadwaita desktop app** that tells you how much real battery time you have left and where the power is going. No telemetry, no cloud, no daemon of its own.

```text
Real battery state (UPower + sysfs fallback)
Estimated autonomy until 5% and 0%
Live consumption: now / average / min / max (W)
Battery health: capacity, cycles, voltage, charge thresholds
System power profiles (Performance / Balanced / Power saver)
Optional Ultra Rescue mode for maximum runtime
Top energy-using processes (CPU-based estimate)
English, Spanish and Chinese UI
```

### How it works (in plain words)

1. Every **2 seconds** the app asks the system for battery data (UPower over D-Bus, falling back to `/sys/class/power_supply`). It keeps a rolling window of the last 60 discharge power samples and computes an exponential moving average (`alpha = 0.3`).
2. With the current energy (Wh) and average discharge rate (W), it estimates **time remaining until 5%** and **until 0%**, shown as the big number at the top. When plugged in, it shows charging status and estimated time to full instead.
3. A second timer (every **3 seconds**) samples CPU usage per process with `psutil` and multiplies each process's CPU share by the current system discharge power. This is an **estimate**, not per-process hardware measurement.
4. Power profiles are read from and written to `power-profiles-daemon` when available.
5. **Ultra Rescue** is opt-in: the app calls a small root-owned Rust helper (`/usr/local/sbin/ultra-ahorro`) that applies supported power-saving tweaks and saves the previous state for restoration.

> The process "W" column is an estimate derived from CPU share and total battery power, **not** a real per-process watt measurement.

---

## Compatibility

| Requirement | Details |
| --- | --- |
| **OS** | Linux only (not Windows or macOS) |
| **Python** | ≥ 3.10, with `PyGObject` (`gi`) and `psutil >= 5.9` |
| **UI stack** | GTK 4 + libadwaita 1 (Wayland or X11) |
| **Battery source** | `UPower` on the system D-Bus (`org.freedesktop.UPower`); standalone sysfs fallback in `/sys/class/power_supply` |
| **Power profiles** | Optional: `power-profiles-daemon` (`net.hadess.PowerProfiles`, also checks `org.freedesktop.UPower.PowerProfiles`). Without it, the profile selector is disabled. |
| **Process list** | Requires access to `/proc` via `psutil`; disabled inside the Flatpak sandbox (host `/proc` is not visible). |
| **Ultra Rescue** | Optional: requires building `helper-rs/` as the normal user and installing it with `scripts/ultra-ahorro-helper.sh`. Uses available CPU/backlight sysfs controls, `rfkill` and `powerprofilesctl`; desktop applications are not stopped. |
| **Verified host** | Linux x86_64 · Python 3.15 · GTK 4.24 · libadwaita 1.10 |

**AppImage note:** the AppImage bundles the app code, `psutil`, GTK4/libadwaita libraries and GI typelibs, but uses the **host Python 3 + PyGObject** and host GSettings schemas, so it needs an ABI-compatible Linux host (like the verified one above).

---

## Quick start

### AppImage (no installation)

```bash
chmod +x dist/EnergyGuardian-x86_64.AppImage
./dist/EnergyGuardian-x86_64.AppImage
```

Build it yourself with:

```bash
bash packaging/build-appimage.sh
```

### From source

```bash
python3 -m pip install --user psutil
PYTHONPATH=src python3 -m guardia_energia
```

Or install the package and run the entry point:

```bash
python3 -m pip install --user .
guardia-energia
```

### Flatpak

```bash
flatpak-builder --user --install --force-clean build-dir flatpak/io.github.vashuus.GuardiaEnergia.yml
flatpak run io.github.vashuus.GuardiaEnergia
```

> The Flatpak manifest grants `--socket=system-bus` for UPower / power-profiles-daemon and `--talk-name=org.freedesktop.Flatpak` so the UI can reach the host's Ultra Rescue helper via `flatpak-spawn --host`.

---

## Ultra Rescue helper (optional)

The app itself never needs root. To enable the Ultra Rescue switch:

```bash
cargo build --release --locked --manifest-path helper-rs/Cargo.toml
sudo ./scripts/ultra-ahorro-helper.sh install
```

This installs:

- `/usr/local/sbin/ultra-ahorro` → limits supported CPU policies, disables turbo/boost when available, lowers brightness to 20%, blocks Bluetooth and selects the `power-saver` profile. It saves previous values in `/var/lib/guardia-energia/rescate.state` and keeps that state if restoration is incomplete.
- `/etc/sudoers.d/guardia-energia` → NOPASSWD rules for only the helper's `on` and `off` operations. Status remains unprivileged.

The installer first asks an existing helper to restore its saved state before replacing it. It does not compile code as root. User applications and indexers are intentionally left running because their previous state cannot be reliably restored across desktop sessions.

Manual check:

```bash
/usr/local/sbin/ultra-ahorro status
sudo -n /usr/local/sbin/ultra-ahorro on
sudo -n /usr/local/sbin/ultra-ahorro off
```

To remove both: `sudo ./scripts/ultra-ahorro-helper.sh uninstall`.

---

## Languages

Default: **English**. Also available: **Spanish (`es`)** and **Chinese (`zh`)**.

The UI auto-detects `GUARDIA_LANG` / `ENERGY_GUARDIAN_LANG` or the system locale, and falls back to English:

```bash
GUARDIA_LANG=es PYTHONPATH=src python3 -m guardia_energia
GUARDIA_LANG=zh PYTHONPATH=src python3 -m guardia_energia
```

---

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for details.

---

## Documentation

- [Architecture & data flow](docs/ARCHITECTURE.md) — how the modules talk to UPower, sysfs, D-Bus, `psutil` and the helper.
- [Why these technologies?](docs/TECH_CHOICES.md) — rationale for every library and design choice in the project.
- [Contributing & testing](CONTRIBUTING.md) — how to run checks locally.
- [Testing environment](docs/TESTING.md) — the machine and display where the app was tested.

---

## Project structure

```text
.
├── data/                  # .desktop, AppStream metainfo, SVG icon
├── docs/                  # architecture & technology rationale
├── flatpak/               # Flathub manifest
├── packaging/             # AppImage build recipe + AppRun
├── scripts/               # Ultra Rescue installer and sudoers rule
├── helper-rs/             # Minimal privileged Rust helper
├── src/guardia_energia/
│   ├── app.py             # GTK4/libadwaita UI + refresh loops
│   ├── core/              # i18n-free system logic (battery, power, processes, ultra)
│   ├── i18n/              # en / es / zh catalogs + language detection
│   └── ui/                # window re-exports
└── tests/                 # unittest suite
```

---

## Version status

Version: **0.1.0**

> License: see [LICENSE](LICENSE). Note: `pyproject.toml` and the AppStream metainfo currently declare `GPL-3.0-or-later` while the `LICENSE` file contains MIT text; this should be reconciled before the public release.
