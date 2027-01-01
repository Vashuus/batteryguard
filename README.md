<div align="center">

# Energy Guardian

Battery & power monitor for Linux laptops

[![Python](https://img.shields.io/badge/Python-%3E%3D3.10-3776AB?logo=python&logoColor=white)](#compatibility)
[![GTK](https://img.shields.io/badge/GTK-4%20%2B%20libadwaita-3584E4?logo=gnome&logoColor=white)](#compatibility)
[![Linux](https://img.shields.io/badge/Linux-x86_64-orange?logo=linux&logoColor=white)](#compatibility)
[![i18n](https://img.shields.io/badge/Languages-EN%20%7C%20ES%20%7C%20ZH-2EC27E)](#languages)
[![Status](https://img.shields.io/badge/Version-0.3.0-E5A50A)](#version-status)

*Guardia de Energía · 能量卫士*

</div>

---

## What it does

Energy Guardian is a **small, local GTK4/libadwaita desktop app** that tells you how much real battery time you have left and where the power is going. No telemetry, no cloud, no daemon of its own.

```text
Real battery state (UPower + sysfs power readings)
Estimated autonomy until 5% and 0%
Live consumption: now / average / min / max (W)
Available CPU/package temperature sensors
Battery health: capacity, cycles, voltage, charge thresholds
System power profiles (Performance / Balanced / Power saver)
Optional Ultra Rescue mode for maximum runtime
Clickable process details with a rolling five-minute history
English, Spanish and Chinese UI
```

### How it works (in plain words)

1. Every **2 seconds** the app reads battery data from UPower and `/sys/class/power_supply`. When available, kernel `power_now` or `current_now × voltage_now` is preferred over UPower's smoothed rate; the source is shown in the UI.
2. With the current energy (Wh) and average discharge rate (W), it estimates **time remaining until 5%** and **until 0%**, shown as the big number at the top. When plugged in, it shows charging status and estimated time to full instead.
3. A second timer (every **3 seconds**) samples CPU usage per process with `psutil`. Clicking a process opens graphs for CPU usage, estimated power allocation, and the available system thermal sensor over the last five minutes.
4. Power profiles are read from and written to `power-profiles-daemon` when available.
5. **Ultra Rescue** is opt-in: the app calls a small root-owned Rust helper (`/usr/local/sbin/ultra-ahorro`) that applies supported power-saving tweaks and saves the previous state for restoration.

> Linux laptop batteries generally expose total system power, not direct per-process watts. Process watts are estimates allocated by normalized CPU share. Temperature graphs show a system sensor and correlation only; they cannot identify how many degrees a specific app caused.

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
| **Ultra Rescue** | Optional: install the prebuilt helper for Linux x86_64 or build `helper-rs/` from source, then install it with `scripts/ultra-ahorro-helper.sh`. Uses available CPU/backlight sysfs controls, `rfkill` and `powerprofilesctl`; desktop applications are not stopped. |
| **Verified host** | Linux x86_64 · Python 3.15 · GTK 4.24 · libadwaita 1.10 |

**AppImage note:** the AppImage bundles the app code, stable-ABI `psutil`, GTK4/libadwaita libraries and GI typelibs, but uses the **host Python 3 + PyGObject** and host GSettings schemas.

---

## Quick start

### AppImage (Linux x86_64, no installation)

1. Download `EnergyGuardian-x86_64.AppImage` from the [0.3.0 release](https://github.com/Vashuus/batteryguard/releases/tag/v0.3.0) (and `SHA256SUMS` to verify it).
2. In a terminal, go to the download folder, check the file, make it executable, and launch it:

```bash
cd ~/Downloads
set -o pipefail
grep ' EnergyGuardian-x86_64.AppImage$' SHA256SUMS | sha256sum -c -
chmod +x EnergyGuardian-x86_64.AppImage
./EnergyGuardian-x86_64.AppImage
```

The AppImage does not need to be installed and the app itself does not need root. It bundles Energy Guardian, `psutil`, GTK4/libadwaita libraries, and GI typelibs, but uses your system's Python 3, PyGObject (`gi`), and GSettings schemas. If it reports that `gi` or a GTK typelib is missing, install the Python GTK bindings for your distribution (for example, on Debian/Ubuntu: `sudo apt install python3-gi`; on Fedora: `sudo dnf install python3-gobject`).

To update, download the newer AppImage and repeat the steps. Your existing download is not modified.

Build the AppImage yourself from a checkout with:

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

## Ultra Rescue (HUR) helper (optional)

Ultra Rescue (HUR, *Helper Ultra Rescue*) is optional. The AppImage does not include or install the system helper. Once enabled, the switch in Energy Guardian applies supported power-saving controls: limits supported CPU policies, disables turbo/boost where available, lowers brightness to 20%, blocks Bluetooth, and selects the `power-saver` profile. Available controls depend on the laptop and its drivers. It saves the previous state so that switching HUR off restores it; it does not stop desktop apps.

The app itself does not run as root. Install the helper once to enable the switch. From a source checkout, build and install it with:

```bash
cargo build --release --locked --manifest-path helper-rs/Cargo.toml
sudo ./scripts/ultra-ahorro-helper.sh install
```

The installer puts the root-owned helper at `/usr/local/sbin/ultra-ahorro` and installs a sudoers rule that permits only its `on` and `off` actions without a password. It does not compile code as root. The helper records state in `/var/lib/guardia-energia/rescate.state`; if restoration is incomplete, it keeps the saved state for recovery. The installer also attempts to restore an active helper before replacing it.

To install the prebuilt helper for Linux x86_64 from the release instead, clone the matching source tag (which contains the installer and sudoers rule), download the helper and checksum, verify it, and install:

```bash
git clone --depth 1 --branch v0.3.0 https://github.com/Vashuus/batteryguard.git
cd batteryguard
set -o pipefail
curl -fL -o ultra-ahorro-linux-x86_64 \
  https://github.com/Vashuus/batteryguard/releases/download/v0.3.0/ultra-ahorro-linux-x86_64
curl -fL -o SHA256SUMS \
  https://github.com/Vashuus/batteryguard/releases/download/v0.3.0/SHA256SUMS
grep ' ultra-ahorro-linux-x86_64$' SHA256SUMS | sha256sum -c -
mkdir -p helper-rs/target/release
install -m 0755 ultra-ahorro-linux-x86_64 helper-rs/target/release/ultra-ahorro
sudo ./scripts/ultra-ahorro-helper.sh install
```

After installation, open Energy Guardian and enable the Ultra Rescue switch. You can check its status from a terminal; status is unprivileged:

```bash
/usr/local/sbin/ultra-ahorro status
```

If you need to restore manually, run `sudo /usr/local/sbin/ultra-ahorro off`. To remove the helper and its sudoers rule, use `sudo ./scripts/ultra-ahorro-helper.sh uninstall` from the same checkout. Uninstallation attempts to restore saved settings first and stops if restoration fails.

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

Version: **0.3.0**

> License: MIT; see [LICENSE](LICENSE).
