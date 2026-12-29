# 🏗️ Architecture & data flow

Energy Guardian is a single-process GTK application with a thin UI on top of four independent, i18n-free system clients.

```text
                       ┌──────────────────────────────────────┐
                       │         app.py (GTK4 / libadwaita)   │
                       │  GuardiaApp → GuardiaWindow           │
                       │  refresh_all() every 2 s              │
                       │  _render_processes() every 3 s        │
                       └───┬─────────┬──────────┬─────────┬───┘
                           │         │          │         │
            ┌──────────────▼──┐ ┌────▼─────┐ ┌───▼─────┐ ┌▼──────────┐
            │ core/battery.py │ │core/     │ │core/    │ │core/ultra │
            │ UPowerClient    │ │power.py  │ │processes│ │.py        │
            └───┬─────────┬───┘ └────┬─────┘ └───┬─────┘ └────┬─────┘
                │         │          │            │             │
        system D-Bus   /sys/class    system D-Bus  /proc     /usr/local/sbin/
     org.freedesktop.  power_supply  net.hadess.   psutil    ultra-ahorro
         UPower                      PowerProfiles            (root helper)
```

## 📦 Modules

| Path | Responsibility |
| --- | --- |
| `src/guardia_energia/app.py` | Application, main window, widgets, formatting, timers, actions and toasts. |
| `src/guardia_energia/core/battery.py` | `DeviceInfo`, `SystemSnapshot`, `UPowerClient`, sysfs enrichment + fallback, `health_code`/`health_label`, `clamp`. |
| `src/guardia_energia/core/power.py` | `PowerProfilesState`, `PowerProfilesClient` (`get_state`, `set_profile`), `PROFILES`. |
| `src/guardia_energia/core/processes.py` | `ProcessSample`, `ProcessMonitor`, availability checks, CPU sampling, `terminate`/`kill`. |
| `src/guardia_energia/core/ultra.py` | `UltraStatus`, helper command construction, `get_status`, `toggle`. |
| `src/guardia_energia/i18n/` | Language detection, `t()`, `status_label`, `profile_label`, `tech_label`, `decimal_point`, `en`/`es`/`zh` catalogs. |
| `src/guardia_energia/{battery,power,processes,ultra}.py` | Compatibility re-exports of `core.*`. |
| `src/guardia_energia/ui/` | Re-exports `GuardiaApp` / `GuardiaWindow` from `app.py`. |
| `scripts/` | Root helper, installer and sudoers rule. |

## 🔄 Refresh loops

- **Power/battery loop (`POLL_SECONDS = 2`)**: `GLib.timeout_add_seconds` → `refresh_all(force_status=False)` → `UPowerClient.snapshot()` → update rolling samples (`deque(maxlen=60)`), EMA (`alpha = 0.3`) → render hero, live tiles, battery analysis and profile UI. Manual refresh and Ultra toggle also pass `force_status=True` to sync the Ultra state.
- **Process loop (`PROCESS_SECONDS = 3`)**: `GLib.timeout_add_seconds` → `ProcessMonitor.sample(discharge_w, limit=8)` → render top 8 `Adw.ActionRow` entries with per-row menus (`win.proc-term`, `win.proc-kill`).
- Both timer IDs are tracked in `_timer_ids` and removed on `close-request` and application `shutdown`.

## ⏱️ Autonomy calculation

The primary battery is chosen via `_select_primary_battery` (UPower display device, otherwise the present battery with energy data, otherwise sysfs display device).

When discharging (`state == 2`), discharge rates `> 0.05 W` are pushed into `_samples` and into `_ema_rate`. The hero shows:

```text
usable = max(0, energy_now - 0.05 × energy_full)
time_to_5%  = usable / ema_rate × 3600
time_to_0%  = energy_now / ema_rate × 3600
```

The "With Ultra Rescue" hint uses a 25–35% lower wattage projection (`avg × 0.75` to `avg × 0.65`) when Rescue is not active. When plugged in or charging, the hero shows AC status, `time_to_full` (if reported) and charging text instead.

## 🩺 Battery health

`DeviceInfo.health_percent` prefers UPower's `Capacity`, then `energy_full / energy_full_design`, then `charge_full / charge_full_design` (sysfs). `health_code()` maps to `excellent` (≥90), `good` (≥80), `ok` (≥70), `bad` (<70), plus `unknown`. Charge thresholds prefer sysfs `charge_control_*` over UPower's properties, treating `0/0` as unknown.

## 📊 Process estimate

`ProcessMonitor.sample()` reads system and per-process `cpu_percent(interval=None)` (with a normalization heuristic for multi-core values), computes each process's CPU share capped to `[0, 1]` and multiplies by the current discharge power. The first call primes `psutil` and returns an empty list; subsequent ticks fill the list. Results are sorted by estimated watts then CPU%. CPU percentages and confirmation dialogs are localized via `i18n.decimal_point()`.

## 🚨 Ultra Rescue contract

```text
app.py → core/ultra.py → [sudo -n | flatpak-spawn --host sudo -n] /usr/local/sbin/ultra-ahorro {status|toggle}
                                      ↓
                       /var/lib/guardia-energia/rescate.state
                       ACTIVE=1 (active) / file absent (inactive)
```

- `status` runs without `sudo` and parses `active` / `inactive` (plus legacy strings), with a direct state-file fallback.
- `toggle` runs with `sudo -n` (or `pkexec` fallback on host) and returns `UltraStatus.error_code` (`ok`, `not_installed`, `not_authorized`, `other`).
- `app.py` maps `error_code` and `status.active` to localized toasts and switch state; it never parses English error text.
