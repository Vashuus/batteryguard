# 🧪 Testing environment

This is the machine and environment where Energy Guardian was tested. All checks below were run on this host.

## Host / environment

- **OS**: Linux x86_64 (container/VM with X11/Wayland via Xwayland)
- **Python**: 3.15 (also required: >= 3.10 by the project)
- **PyGObject (`gi`)**: available; typelibs for GTK 4.0 and Adw 1 are installed (GTK 4.24, libadwaita 1.10)
- **psutil**: 7.2.2 (>= 5.9 required)
- **Tools**: `mksquashfs` (AppImage), `appimagetool` (downloaded), `appstreamcli`, `ffmpeg`/`ImageMagick` (for screenshots/icon conversion)
- **Display**: X11/Wayland available (the app was smoke-tested with GTK4 real windows)

## Test suite

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Result: **43 tests, all passing** — covering i18n parity (en/es/zh), battery math and sysfs/UPower contracts, power-profile D-Bus mocks, Ultra Rescue status parsing and sudo behavior, process-monitor availability, and static AST/symtable checks for undefined names in `app.py` and `core/`.

## AppImage

The AppImage was built with `bash packaging/build-appimage.sh` into `dist/EnergyGuardian-x86_64.AppImage`. It uses the host Python 3 + PyGObject and host GSettings schemas, so it requires an ABI-compatible host (GTK 4.24 / libadwaita 1.10).

## Ultra Rescue (not tested with root)

The Ultra Rescue helper requires root. `status` works without root; `toggle` needs the sudoers rule installed via `scripts/ultra-ahorro-helper.sh install`.
