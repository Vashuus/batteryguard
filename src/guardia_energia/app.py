"""GTK4/libadwaita application for Energy Guardian."""
from __future__ import annotations

import logging
import math
import sys
import time
from collections import deque
from typing import Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .core.battery import (
    DeviceInfo,
    SystemSnapshot,
    UPowerClient,
    clamp,
    health_label,
)
from .core.process_history import ProcessHistory, ProcessIdentity
from .core.power import PROFILES, PowerProfilesClient
from .core.processes import ProcessMonitor
from .core.thermal import ThermalReading, read_primary_temperature
from .core.ultra import get_status as ultra_get_status
from .core.ultra import set_active as ultra_set_active
from .i18n import decimal_point, profile_label, t, tech_label

log = logging.getLogger(__name__)

APP_ID = "io.github.vashuus.GuardiaEnergia"
DEFAULT_WIDTH = 760
DEFAULT_HEIGHT = 720
POLL_SECONDS = 2
PROCESS_SECONDS = 3

PROFILE_LABELS = {p: profile_label(p) for p in PROFILES}
LABEL_TO_PROFILE = {v: k for k, v in PROFILE_LABELS.items()}


def _fmt_watts_plain(value: Optional[float]) -> str:
    """Format a tile value with unit."""
    if value is None:
        return "—"
    v = max(0.0, float(value))
    if v >= 100:
        s = f"{v:.0f}"
    elif v >= 10:
        s = f"{v:.1f}"
    else:
        s = f"{v:.2f}"
    return s.replace(".", decimal_point()) + " W"


def _fmt_wh(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value:.1f}".replace(".", decimal_point()) + " Wh"

def _fmt_duration(seconds: Optional[float]) -> str:
    if seconds is None or seconds <= 0:
        return t("time.unknown")
    total = int(seconds)
    h = total // 3600
    m = (total % 3600) // 60
    if h > 0:
        return t("time.hm", h=h, m=m)
    return t("time.m", m=max(1, m) if total > 0 else 0)



def _fmt_percent(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{value:.0f}%"


def _fmt_voltage(value: Optional[float]) -> str:
    if value is None or value <= 0:
        return "—"
    return f"{value:.2f}".replace(".", decimal_point()) + " V"


def _mask_serial(serial: str) -> str:
    s = (serial or "").strip()
    if not s:
        return "—"
    if len(s) <= 4:
        return "•" * len(s)
    return "•" * (len(s) - 4) + s[-4:]


def _css() -> str:
    return """
    .hero-title { font-size: 42px; font-weight: 800; letter-spacing: -0.5px; }
    .hero-sub { font-size: 14px; opacity: 0.85; }
    .dim { opacity: 0.75; }
    .metric-value { font-size: 24px; font-weight: 700; font-family: monospace; font-feature-settings: "tnum" 1; }
    .metric-label { font-size: 12px; opacity: 0.8; }
    .card { padding: 12px; }
    .section-title { font-weight: 700; font-size: 13px; opacity: 0.9; }
    .good { color: #2ec27e; }
    .warn { color: #e5a50a; }
    .bad { color: #e01b24; }
    .health-badge { padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }
    .health-excellent { background: alpha(#2ec27e, 0.2); color: #1a7a4f; }
    .health-good { background: alpha(#26a269, 0.2); color: #1a7a4f; }
    .health-ok { background: alpha(#e5a50a, 0.2); color: #8a5a00; }
    .health-bad { background: alpha(#e01b24, 0.18); color: #a11116; }
    .health-unknown { background: alpha(#777777, 0.18); color: #555555; }
    .small-mono { font-family: monospace; font-size: 12px; }
    .status-dot { color: #2ec27e; font-weight: 700; }
    .muted { opacity: 0.7; }
    .pill { border-radius: 999px; padding: 4px 10px; background: alpha(currentColor, 0.08); }
    """


class MetricTile(Gtk.Box):
    def __init__(self, label: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("card")
        self.value_label = Gtk.Label(label="—", xalign=0)
        self.value_label.add_css_class("metric-value")
        self.name_label = Gtk.Label(label=label, xalign=0)
        self.name_label.add_css_class("metric-label")
        self.append(self.value_label)
        self.append(self.name_label)

    def set_value(self, text: str) -> None:
        self.value_label.set_text(text)


class GuardiaWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app)
        self.set_title(t("app.name"))
        self.set_default_size(DEFAULT_WIDTH, DEFAULT_HEIGHT)

        # Clients/state
        self.upower = UPowerClient()
        self.ppd = PowerProfilesClient()
        self.procmon = ProcessMonitor()
        self.thermal_reading: Optional[ThermalReading] = None
        self._process_history = ProcessHistory()
        self._process_detail_key: Optional[ProcessIdentity] = None
        self._process_detail_dialog: Optional[Gtk.Window] = None
        self._process_detail_charts: list[Gtk.DrawingArea] = []
        self._process_detail_temp_delta: Optional[Gtk.Label] = None
        self._samples: deque[float] = deque(maxlen=60)  # W samples (discharge)
        self._ema_rate: Optional[float] = None
        self._last_snapshot: Optional[SystemSnapshot] = None
        self._serial_revealed = False
        self._ultra_active = False
        self._updating_profile_combo = False
        self._updating_ultra = False
        self._proc_actions_installed = False
        self._profile_choices: list[str] = []
        self._proc_cpu: dict[int, float] = {}
        self._proc_names: dict[int, str] = {}
        self._closing = False

        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        toolbar = Adw.ToolbarView()
        self.toast_overlay.set_child(toolbar)

        header = Adw.HeaderBar()
        title = Adw.WindowTitle.new(t("app.name"), t("app.subtitle"))
        header.set_title_widget(title)
        self.refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        self.refresh_btn.set_tooltip_text(t("header.refresh"))
        self.refresh_btn.connect("clicked", lambda *_: self.refresh_all(force_status=True))
        header.pack_end(self.refresh_btn)
        toolbar.add_top_bar(header)

        self.scrolled = Gtk.ScrolledWindow(vexpand=True)
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        toolbar.set_content(self.scrolled)

        clamp = Adw.Clamp(maximum_size=980, tightening_threshold=700)
        clamp.set_margin_top(12)
        clamp.set_margin_bottom(18)
        clamp.set_margin_start(12)
        clamp.set_margin_end(12)
        self.scrolled.set_child(clamp)

        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        clamp.set_child(self.main_box)

        self._build_hero()
        self._build_ultra()
        self._build_live()
        self._build_battery_analysis()
        self._build_processes()

        self._load_css()

        # Timers
        self._timer_ids = [
            GLib.timeout_add_seconds(POLL_SECONDS, self._tick),
            GLib.timeout_add_seconds(PROCESS_SECONDS, self._tick_processes),
        ]
        self.connect("close-request", self._on_close_request)

        # Initial load
        self.refresh_all(force_status=True)
        self._tick_processes()

    # ---------- UI builders ----------
    def _load_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(_css().encode("utf-8"))
        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _section(self, title: str, subtitle: str = "") -> tuple[Gtk.Box, Gtk.Box]:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        hdr = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        lbl = Gtk.Label(label=title, xalign=0)
        lbl.add_css_class("section-title")
        hdr.append(lbl)
        if subtitle:
            sub = Gtk.Label(label=subtitle, xalign=0)
            sub.add_css_class("dim")
            sub.set_wrap(True)
            hdr.append(sub)
        box.append(hdr)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(content)
        self.main_box.append(box)
        return box, content

    def _remove_timers(self) -> None:
        for source_id in getattr(self, "_timer_ids", []):
            try:
                GLib.source_remove(source_id)
            except Exception:
                pass
        self._timer_ids = []

    def _on_close_request(self, *_args) -> bool:
        self._closing = True
        self._remove_timers()
        return False

    def _build_hero(self) -> None:
        _, content = self._section(t("section.autonomy"))
        frame = Gtk.Frame()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        outer.set_margin_top(14)
        outer.set_margin_bottom(14)
        outer.set_margin_start(14)
        outer.set_margin_end(14)
        frame.set_child(outer)
        content.append(frame)

        self.hero_time = Gtk.Label(label=t("hero.calculating"), xalign=0)
        self.hero_time.add_css_class("hero-title")
        outer.append(self.hero_time)

        self.hero_sub = Gtk.Label(label=t("hero.until_5"), xalign=0)
        self.hero_sub.add_css_class("hero-sub")
        outer.append(self.hero_sub)

        self.hero_level = Gtk.LevelBar()
        self.hero_level.set_min_value(0.0)
        self.hero_level.set_max_value(100.0)
        self.hero_level.set_value(0.0)
        self.hero_level.set_hexpand(True)
        outer.append(self.hero_level)

        info_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hero_percent = Gtk.Label(label="—", xalign=0)
        self.hero_percent.add_css_class("dim")
        self.hero_wh = Gtk.Label(label="", xalign=1)
        self.hero_wh.set_hexpand(True)
        self.hero_wh.add_css_class("dim")
        info_row.append(self.hero_percent)
        info_row.append(self.hero_wh)
        outer.append(info_row)

        self.hero_hint = Gtk.Label(label="", xalign=0)
        self.hero_hint.set_wrap(True)
        self.hero_hint.add_css_class("dim")
        outer.append(self.hero_hint)

    def _build_ultra(self) -> None:
        _, content = self._section(t("section.rescue"))
        group = Adw.PreferencesGroup()
        content.append(group)

        self.ultra_row = Adw.SwitchRow()
        self.ultra_row.set_title(t("ultra.title"))
        self.ultra_row.set_subtitle(t("ultra.subtitle"))
        self.ultra_row.connect("notify::active", self._on_ultra_toggled)
        group.add(self.ultra_row)

        exp = Adw.ExpanderRow()
        exp.set_title(t("ultra.what_title"))
        exp.set_subtitle(t("ultra.what_subtitle"))
        group.add(exp)
        explain = Adw.ActionRow()
        explain.set_title(t("ultra.what_body"))
        explain.set_title_lines(4)
        explain.set_subtitle(t("ultra.compare"))
        exp.add_row(explain)

        self.ultra_status = Gtk.Label(label="", xalign=0)
        self.ultra_status.set_wrap(True)
        self.ultra_status.add_css_class("dim")
        self.ultra_status.set_margin_start(6)
        content.append(self.ultra_status)

    def _build_live(self) -> None:
        _, content = self._section(t("section.live"))
        grid = Gtk.Grid(column_spacing=10, row_spacing=10)
        grid.set_column_homogeneous(True)
        content.append(grid)

        self.tile_now = MetricTile(t("live.now"))
        self.tile_avg = MetricTile(t("live.avg"))
        self.tile_min = MetricTile(t("live.min"))
        self.tile_max = MetricTile(t("live.max"))
        for i, tile in enumerate([self.tile_now, self.tile_avg, self.tile_min, self.tile_max]):
            frame = Gtk.Frame()
            frame.set_child(tile)
            grid.attach(frame, i % 4, i // 4, 1, 1)

        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        mode_box.set_margin_top(4)
        content.append(mode_box)

        mode_label = Gtk.Label(label=t("live.mode"), xalign=0)
        mode_label.add_css_class("dim")
        mode_box.append(mode_label)

        self.profile_model = Gtk.StringList.new([profile_label(p) for p in PROFILES])
        self.profile_combo = Gtk.DropDown(model=self.profile_model)
        self.profile_combo.set_hexpand(False)
        self.profile_combo.connect("notify::selected", self._on_profile_changed)
        mode_box.append(self.profile_combo)

        self.profile_status = Gtk.Label(label="", xalign=0)
        self.profile_status.add_css_class("dim")
        self.profile_status.set_hexpand(True)
        mode_box.append(self.profile_status)

        live_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.live_dot = Gtk.Label(label=t("live.live"), xalign=0)
        self.live_dot.add_css_class("status-dot")
        self.live_energy = Gtk.Label(label=t("live.remaining_energy", wh="—"), xalign=0)
        self.live_energy.add_css_class("dim")
        self.live_energy.set_hexpand(True)
        live_row.append(self.live_dot)
        live_row.append(self.live_energy)
        content.append(live_row)

        self.power_source = Gtk.Label(label="", xalign=0)
        self.power_source.add_css_class("dim")
        content.append(self.power_source)

    def _build_battery_analysis(self) -> None:
        header_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label=t("section.battery"), xalign=0)
        lbl.add_css_class("section-title")
        lbl.set_hexpand(True)
        header_box.append(lbl)
        self.rescan_btn = Gtk.Button(label=t("battery.rescan"))
        self.rescan_btn.connect("clicked", lambda *_: self.refresh_all(force_status=True))
        header_box.append(self.rescan_btn)
        self.main_box.append(header_box)

        frame = Gtk.Frame()
        self.analysis_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.analysis_box.set_margin_top(10)
        self.analysis_box.set_margin_bottom(10)
        self.analysis_box.set_margin_start(12)
        self.analysis_box.set_margin_end(12)
        frame.set_child(self.analysis_box)
        self.main_box.append(frame)

        # rows
        self.row_vendor = self._info_row(t("row.vendor"), "—")
        self.row_model = self._info_row(t("row.model"), "—")
        self.row_tech = self._info_row(t("row.technology"), "—")
        self.row_serial = self._serial_row()
        self.row_design = self._info_row(t("row.design_capacity"), "—")
        self.row_full = self._info_row(t("row.current_capacity"), "—")
        self.row_health = self._health_row()
        self.row_cycles = self._info_row(t("row.cycles"), "—")
        self.row_voltage = self._info_row(t("row.voltage"), "—")
        self.row_thresholds = self._info_row(t("row.thresholds"), "—")
        self.analysis_note = Gtk.Label(label="", xalign=0)
        self.analysis_note.set_wrap(True)
        self.analysis_note.add_css_class("dim")
        self.analysis_note.set_margin_top(6)
        self.analysis_box.append(self.analysis_note)

    def _info_row(self, label: str, value: str) -> Gtk.Label:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        k = Gtk.Label(label=label, xalign=0)
        k.add_css_class("dim")
        k.set_size_request(180, -1)
        v = Gtk.Label(label=value, xalign=0)
        v.set_selectable(True)
        v.set_hexpand(True)
        v.set_wrap(True)
        row.append(k)
        row.append(v)
        self.analysis_box.append(row)
        return v

    def _serial_row(self) -> Gtk.Label:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        k = Gtk.Label(label=t("row.serial"), xalign=0)
        k.add_css_class("dim")
        k.set_size_request(180, -1)
        v = Gtk.Label(label="—", xalign=0)
        v.set_hexpand(True)
        v.set_selectable(True)
        self.serial_toggle = Gtk.Button(label=t("battery.show"))
        self.serial_toggle.add_css_class("flat")
        self.serial_toggle.connect("clicked", self._on_toggle_serial)
        row.append(k)
        row.append(v)
        row.append(self.serial_toggle)
        self.analysis_box.append(row)
        return v

    def _health_row(self) -> tuple[Gtk.Label, Gtk.LevelBar, Gtk.Label]:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        k = Gtk.Label(label=t("row.health"), xalign=0)
        k.add_css_class("dim")
        k.set_size_request(180, -1)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_hexpand(True)
        pct = Gtk.Label(label="—", xalign=0)
        pct.set_width_chars(6)
        bar = Gtk.LevelBar(min_value=0, max_value=100)
        bar.set_value(0)
        bar.set_hexpand(True)
        badge = Gtk.Label(label="")
        badge.add_css_class("health-badge")
        badge.add_css_class("health-unknown")
        box.append(pct)
        box.append(bar)
        box.append(badge)
        row.append(k)
        row.append(box)
        self.analysis_box.append(row)
        return (pct, bar, badge)

    def _build_processes(self) -> None:
        _, content = self._section(t("proc.section_title").upper(), t("proc.section_sub"))
        frame = Gtk.Frame()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(8)
        box.set_margin_end(8)
        frame.set_child(box)
        content.append(frame)

        self.process_info = Gtk.Label(label=t("proc.loading"), xalign=0)
        self.process_info.add_css_class("dim")
        self.process_info.set_wrap(True)
        box.append(self.process_info)

        self.thermal_info = Gtk.Label(label=t("thermal.unavailable"), xalign=0)
        self.thermal_info.add_css_class("dim")
        self.thermal_info.set_wrap(True)
        box.append(self.thermal_info)

        self.process_list = Gtk.ListBox()
        self.process_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.process_list.add_css_class("boxed-list")
        box.append(self.process_list)

    # ---------- actions ----------
    def toast(self, text: str) -> None:
        self.toast_overlay.add_toast(Adw.Toast.new(text))

    def _on_toggle_serial(self, _btn: Gtk.Button) -> None:
        self._serial_revealed = not self._serial_revealed
        self.serial_toggle.set_label(t("battery.hide") if self._serial_revealed else t("battery.show"))
        self._render_battery_analysis(self._last_snapshot)

    def _on_ultra_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        # Avoid re-entrant when we update programmatically
        if getattr(self, "_updating_ultra", False):
            return
        want = bool(row.get_active())
        self.ultra_row.set_sensitive(False)
        self.ultra_status.set_text(t("ultra.applying"))

        def work():
            res = ultra_set_active(want)
            GLib.idle_add(self._finish_ultra_toggle, res, want)

        GLib.Thread.new(None, work)

    @staticmethod
    def _ultra_unavailable_text(status) -> str:
        err_code = getattr(status, "error_code", "") or ""
        if err_code == "not_authorized":
            return t("ultra.not_authorized")
        return t("ultra.not_available", hint="/usr/local/sbin/ultra-ahorro")

    def _finish_ultra_toggle(self, status, want: bool) -> bool:
        if self._closing:
            return False
        self._updating_ultra = True
        try:
            if status.available:
                actual = bool(status.active)
                self.ultra_row.set_active(actual)
                self._ultra_active = actual
                self.ultra_row.set_sensitive(True)
                self.ultra_status.set_text(t("ultra.status_active") if actual else t("ultra.status_inactive"))
                # Toast based on actual state; use error_code instead of matching English text.
                err_code = getattr(status, "error_code", "") or ""
                if actual == want and err_code in ("", "ok"):
                    self.toast(t("ultra.enabled_toast") if actual else t("ultra.disabled_toast"))
                elif err_code == "not_authorized":
                    self.toast(t("ultra.not_authorized"))
                elif err_code == "not_installed":
                    self.toast(t("ultra.not_installed"))
                elif err_code == "other":
                    self.toast(t("ultra.error_generic"))
                else:
                    # State differs but no explicit error; still report actual state.
                    self.toast(t("ultra.status_active") if actual else t("ultra.status_inactive"))
            else:
                # unavailable - revert
                self.ultra_row.set_active(not want)
                self._ultra_active = not want
                self.ultra_row.set_sensitive(False)
                msg = self._ultra_unavailable_text(status)
                self.ultra_status.set_text(msg)
                self.toast(msg)
        finally:
            self._updating_ultra = False
        self._render_hero(getattr(self, "_last_snapshot", None))
        return False

    def _on_profile_changed(self, combo: Gtk.DropDown, _pspec) -> None:
        if self._updating_profile_combo:
            return
        idx = combo.get_selected()
        if idx < 0 or idx == Gtk.INVALID_LIST_POSITION:
            return
        label = self.profile_model.get_string(idx) or ""
        profile = LABEL_TO_PROFILE.get(label)
        if not profile and 0 <= idx < len(self._profile_choices):
            profile = self._profile_choices[idx]
        if not profile:
            profile = label
        if not profile:
            return
        setter = getattr(self.ppd, "set_active_profile", None) or getattr(self.ppd, "set_profile", None)
        if setter is None:
            ok, err = False, "unavailable"
        else:
            try:
                ok, err = setter(profile)
            except Exception as e:
                ok, err = False, str(e)
        if ok:
            disp_label = profile_label(profile)
            self.toast(t("toast.profile_set", profile=disp_label))
            self.profile_status.set_text("")
        else:
            self.toast(t("toast.profile_error", err=(err or "")[:120]))
            self.profile_status.set_text(t("toast.profile_error", err=(err or "")[:120]))
            # revert to actual
            self._sync_profile_ui()

    # ---------- refresh/render ----------
    def _tick(self) -> bool:
        if self._closing:
            return False
        try:
            self.refresh_all(force_status=False)
        except Exception as e:
            log.exception("Update error: %s", e)
        return True

    def _tick_processes(self) -> bool:
        if self._closing:
            return False
        try:
            self._render_processes()
        except Exception as e:
            log.exception("Process update error: %s", e)
        return True

    def refresh_all(self, force_status: bool = False) -> None:
        snap = None
        try:
            snap = self.upower.snapshot()
        except Exception as e:
            log.warning("Could not read UPower: %s", e)
        self._last_snapshot = snap
        self._update_power_samples(snap)
        self._render_hero(snap)
        self._render_live(snap)
        self._render_battery_analysis(snap)
        self._sync_profile_ui()
        if force_status:
            self._sync_ultra_ui()

    def _select_primary_battery(self, snap: Optional[SystemSnapshot]) -> Optional[DeviceInfo]:
        if not snap:
            return None
        if snap.display and snap.display.is_battery:
            return snap.display
        bats = [b for b in snap.batteries if b.present]
        if bats:
            # prefer the one with energy data
            bats.sort(key=lambda b: (b.energy_full > 0, b.energy > 0, b.percentage), reverse=True)
            return bats[0]
        return snap.display if (snap.display and snap.display.kind == 2) else None

    def _is_charging_or_ac(self, snap: Optional[SystemSnapshot], bat: Optional[DeviceInfo]) -> bool:
        if not snap:
            return False
        if bat and bat.state in (1, 4, 5):  # charging, fully charged, pending charge
            return True
        return bool(snap.on_ac and (not bat or bat.state != 2))

    def _update_power_samples(self, snap: Optional[SystemSnapshot]) -> None:
        bat = self._select_primary_battery(snap)
        if not bat:
            return
        rate = bat.energy_rate or 0.0
        state = bat.state
        # Only sample discharge-like rates for autonomy/min/max stats
        if state == 2:  # discharging
            # ignore absurdly tiny pending-like values
            if rate > 0.05:
                self._samples.append(rate)
                if self._ema_rate is None:
                    self._ema_rate = rate
                else:
                    alpha = 0.3
                    self._ema_rate = alpha * rate + (1 - alpha) * self._ema_rate
        elif state in (1, 5):
            # charging: keep samples but don't feed discharge avg; we still expose current rate
            pass
        else:
            # pending discharge/full/unknown: only accept meaningful rate
            if rate > 0.5:
                self._samples.append(rate)
                if self._ema_rate is None:
                    self._ema_rate = rate
                else:
                    alpha = 0.3
                    self._ema_rate = alpha * rate + (1 - alpha) * self._ema_rate

    def _render_hero(self, snap: Optional[SystemSnapshot]) -> None:
        bat = self._select_primary_battery(snap)
        if not snap or not bat or not snap.has_battery:
            self.hero_time.set_text(t("hero.no_battery"))
            self.hero_sub.set_text(t("analysis.no_battery"))
            self.hero_level.set_value(0)
            self.hero_percent.set_text("—")
            self.hero_wh.set_text("")
            self.hero_hint.set_text(t("hero.no_battery_hint"))
            return

        pct = clamp(float(bat.percentage or 0.0), 0.0, 100.0)
        self.hero_level.set_value(pct)
        self.hero_percent.set_text(f"{pct:.0f}%")
        if bat.energy_full > 0:
            self.hero_wh.set_text(f"{bat.energy:.1f} / {bat.energy_full:.1f} Wh".replace(".", decimal_point()))
        else:
            self.hero_wh.set_text("")

        charging = self._is_charging_or_ac(snap, bat)
        if charging:
            self.hero_time.set_text(t("hero.on_ac"))
            if bat.time_to_full and bat.time_to_full > 0:
                self.hero_sub.set_text(t("hero.eta_full", time=_fmt_duration(bat.time_to_full)))
            elif bat.state == 4:
                self.hero_sub.set_text(t("hero.battery_full"))
            else:
                self.hero_sub.set_text(t("status.charging"))
            hint = t("hero.on_ac_hint")
            if self._ultra_active:
                hint = t("hero.ultra_active")
            self.hero_hint.set_text(hint)
            return

        # Discharging
        avg = self._ema_rate
        energy_now = bat.energy
        energy_full = bat.energy_full
        if avg and avg > 0.05 and energy_now > 0:
            # Time to 5%
            target_wh = (energy_full * 0.05) if energy_full > 0 else 0.0
            usable = max(0.0, energy_now - target_wh)
            sec_to_5 = (usable / avg) * 3600.0
            sec_to_0 = (energy_now / avg) * 3600.0
            self.hero_time.set_text(_fmt_duration(sec_to_5))
            self.hero_sub.set_text(t("hero.until_5") + " · " + t("hero.until_0_full", time=_fmt_duration(sec_to_0)))
        else:
            self.hero_time.set_text(t("hero.calculating"))
            if bat.time_to_empty and bat.time_to_empty > 0:
                self.hero_sub.set_text(t("hero.system_estimate", time=_fmt_duration(bat.time_to_empty)))
            else:
                self.hero_sub.set_text(t("hero.on_ac_hint"))

        # Ultra rescue hint
        if self._ultra_active:
            self.hero_hint.set_text(t("hero.ultra_active"))
        else:
            # estimate 25-35% less W => more time
            if avg and avg > 0.05 and energy_now > 0:
                target_wh = (energy_full * 0.05) if energy_full > 0 else 0.0
                usable = max(0.0, energy_now - target_wh)
                low = (usable / (avg * 0.75)) * 3600.0   # 25% less W
                high = (usable / (avg * 0.65)) * 3600.0  # 35% less W
                self.hero_hint.set_text(t("hero.ultra_range", low=_fmt_duration(low), high=_fmt_duration(high)))
            else:
                self.hero_hint.set_text(t("hero.ultra_range", low="~25%", high="35%"))

        # Low/critical hints
        warn = ""
        if pct < 10:
            warn = t("hero.critical_hint")
            self.hero_hint.add_css_class("bad")
            self.hero_hint.remove_css_class("warn")
        elif pct < 20:
            warn = t("hero.low_hint")
            self.hero_hint.add_css_class("warn")
            self.hero_hint.remove_css_class("bad")
        else:
            self.hero_hint.remove_css_class("warn")
            self.hero_hint.remove_css_class("bad")
        if warn:
            # Append warning to hint
            base = self.hero_hint.get_text() or ""
            if warn not in base:
                self.hero_hint.set_text(base + "  " + warn)

    def _render_live(self, snap: Optional[SystemSnapshot]) -> None:
        bat = self._select_primary_battery(snap)
        if not snap or not bat:
            self.tile_now.set_value("—")
            self.tile_avg.set_value("—")
            self.tile_min.set_value("—")
            self.tile_max.set_value("—")
            self.live_energy.set_text(t("live.remaining_energy_none"))
            self.power_source.set_text(t("live.power_source_unknown"))
            self.profile_status.set_text(t("live.mode_unavailable"))
            return

        if bat.energy_rate_source == "unavailable":
            self.power_source.set_text(t("live.power_source_unknown"))
        else:
            source_key = {
                "sysfs_power_now": "live.source.sysfs_power_now",
                "sysfs_current_voltage": "live.source.sysfs_current_voltage",
            }.get(bat.energy_rate_source, "live.source.upower")
            self.power_source.set_text(t("live.power_source", source=t(source_key)))
        rate = bat.energy_rate if bat.energy_rate and bat.energy_rate > 0 else None
        # For display, show 0.00-ish pending as "—" when not discharging
        if bat.state in (5, 6) and rate is not None and rate < 0.05:
            rate_display = None
        else:
            rate_display = rate

        self.tile_now.set_value(_fmt_watts_plain(rate_display))
        if self._samples:
            avg = sum(self._samples) / len(self._samples)
            self.tile_avg.set_value(_fmt_watts_plain(avg))
            self.tile_min.set_value(_fmt_watts_plain(min(self._samples)))
            self.tile_max.set_value(_fmt_watts_plain(max(self._samples)))
        else:
            # fall back to UPower rate if present
            if rate_display:
                self.tile_avg.set_value(_fmt_watts_plain(rate_display))
                self.tile_min.set_value(_fmt_watts_plain(rate_display))
                self.tile_max.set_value(_fmt_watts_plain(rate_display))
            else:
                self.tile_avg.set_value("—")
                self.tile_min.set_value("—")
                self.tile_max.set_value("—")

        if bat.energy > 0:
            self.live_energy.set_text(t("live.remaining_energy", wh=_fmt_wh(bat.energy)))
        else:
            self.live_energy.set_text(t("live.remaining_energy_none"))

    def _sync_profile_ui(self) -> None:
        reader = getattr(self.ppd, "read_state", None) or getattr(self.ppd, "get_state", None)
        if reader is None:
            self.profile_combo.set_sensitive(False)
            self.profile_status.set_text(t("live.mode_unavailable"))
            return
        try:
            state = reader()
        except Exception as e:
            log.warning("Could not read power profiles: %s", e)
            self.profile_combo.set_sensitive(False)
            self.profile_status.set_text(t("live.mode_unavailable"))
            return
        if not state.available:
            self.profile_combo.set_sensitive(False)
            self.profile_status.set_text(t("live.mode_unavailable"))
            return
        self.profile_combo.set_sensitive(True)
        # Ensure model contains known profiles in order
        known = tuple(PROFILES)
        choices = [p for p in known if p in state.profiles]
        # add any unknown profiles
        for p in state.profiles:
            if p not in choices:
                choices.append(p)
        labels = [PROFILE_LABELS.get(p, p) for p in choices]
        # rebuild model if needed
        current = [self.profile_model.get_string(i) for i in range(self.profile_model.get_n_items())]
        if current != labels and labels:
            self.profile_model.splice(0, self.profile_model.get_n_items(), labels)
        self._profile_choices = choices
        # set active
        active_profile = getattr(state, "active_profile", "") or ""
        active_label = PROFILE_LABELS.get(active_profile, active_profile)
        # find index
        idx = 0
        for i in range(self.profile_model.get_n_items()):
            if self.profile_model.get_string(i) == active_label:
                idx = i
                break
        self._updating_profile_combo = True
        try:
            self.profile_combo.set_selected(idx)
        finally:
            self._updating_profile_combo = False
        if state.performance_degraded:
            self.profile_status.set_text(t("profile.degraded", reason=state.performance_degraded))
        else:
            self.profile_status.set_text("")

    def _sync_ultra_ui(self) -> None:
        status = ultra_get_status()
        self._updating_ultra = True
        try:
            self.ultra_row.set_sensitive(status.available)
            self.ultra_row.set_active(bool(status.active) if status.available else False)
            self._ultra_active = bool(status.active) if status.available else False
        finally:
            self._updating_ultra = False
        if status.available:
            self.ultra_status.set_text(t("ultra.status_active") if status.active else t("ultra.status_inactive"))
        else:
            self.ultra_status.set_text(self._ultra_unavailable_text(status))

    def _render_battery_analysis(self, snap: Optional[SystemSnapshot]) -> None:
        bat = self._select_primary_battery(snap)
        if not snap or not bat or not snap.has_battery:
            self.row_vendor.set_text("—")
            self.row_model.set_text("—")
            self.row_tech.set_text("—")
            self.row_serial.set_text("—")
            self.row_design.set_text("—")
            self.row_full.set_text("—")
            pct_lbl, bar, badge = self.row_health
            pct_lbl.set_text("—")
            bar.set_value(0)
            badge.set_text(t("hero.no_battery"))
            for cls in ["health-excellent","health-good","health-ok","health-bad","health-unknown"]:
                badge.remove_css_class(cls)
            badge.add_css_class("health-unknown")
            self.row_cycles.set_text("—")
            self.row_voltage.set_text("—")
            self.row_thresholds.set_text("—")
            self.analysis_note.set_text(t("analysis.no_battery"))
            return

        self.row_vendor.set_text(bat.vendor or "—")
        self.row_model.set_text(bat.model or "—")
        self.row_tech.set_text(tech_label(getattr(bat, "technology_code", "") or "unknown"))
        serial = bat.serial or ""
        self.row_serial.set_text(serial if self._serial_revealed else _mask_serial(serial))
        self.row_design.set_text(_fmt_wh(bat.energy_full_design) if bat.energy_full_design > 0 else "—")
        self.row_full.set_text(_fmt_wh(bat.energy_full) if bat.energy_full > 0 else "—")

        health = bat.health_percent
        pct_lbl, bar, badge = self.row_health
        code = "unknown"
        if health is None:
            pct_lbl.set_text("—")
            bar.set_value(0)
            label, css = (t("health.unknown"), "health-unknown")
        else:
            pct_lbl.set_text(f"{health:.0f}%")
            bar.set_value(clamp(health, 0, 100))
            code, css = health_label(health)
            label = t(f"health.{code}")
        badge.set_text(label)
        for cls in ["health-excellent","health-good","health-ok","health-bad","health-unknown"]:
            badge.remove_css_class(cls)
        badge.add_css_class(css)

        cycles = bat.charge_cycles
        self.row_cycles.set_text(str(cycles) if cycles is not None and cycles >= 0 else t("value.na"))
        self.row_voltage.set_text(_fmt_voltage(bat.voltage))
        start, end = bat.effective_thresholds()
        if start is None and end is None:
            self.row_thresholds.set_text(t("battery.not_available"))
        else:
            s = f"{start}%" if start is not None else "—"
            e = f"{end}%" if end is not None else "—"
            src = "sysfs" if (bat.sysfs_start_threshold is not None or bat.sysfs_end_threshold is not None) else "UPower"
            self.row_thresholds.set_text(t("battery.thresholds_line", start=s, end=e, source=src))

        # Assessment
        note_parts = []
        if health is not None:
            note_key = "analysis.note_good" if code in ("excellent", "good") else "analysis.note_ok" if code == "ok" else "analysis.note_bad" if code == "bad" else "analysis.note_unknown"
            note_parts.append(t(note_key, pct=f"{health:.0f}"))
        sc_attr = getattr(bat, "state_code", "")
        sc = sc_attr() if callable(sc_attr) else str(sc_attr or "")
        if sc == "discharging":
            note_parts.append(t("hero.on_ac_hint"))
        elif sc in ("charging", "pending_charge", "full"):
            note_parts.append(t("hero.on_ac_full"))
        if cycles is not None and cycles >= 0:
            note_parts.append(f"{t('row.cycles')}: {cycles}.")
        if not note_parts:
            note_parts.append(t("about.data_source"))
        self.analysis_note.set_text(" ".join(note_parts))

    def _clear_process_list(self) -> None:
        child = self.process_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self.process_list.remove(child)
            child = next_child

    def _render_processes(self) -> None:
        self.thermal_reading = read_primary_temperature()
        if self.thermal_reading:
            temp = f"{self.thermal_reading.temperature_c:.1f}".replace(".", decimal_point())
            self.thermal_info.set_text(
                t(
                    "thermal.current",
                    sensor=self.thermal_reading.name,
                    temperature=temp,
                )
            )
        else:
            self.thermal_info.set_text(t("thermal.unavailable"))

        snap = self._last_snapshot
        bat = self._select_primary_battery(snap)
        discharge_w = None
        if bat and bat.state == 2 and bat.energy_rate and bat.energy_rate > 0.05:
            discharge_w = bat.energy_rate
        elif self._ema_rate and self._ema_rate > 0.05:
            discharge_w = self._ema_rate

        if not self.procmon.available:
            self._clear_process_list()
            self._proc_cpu = {}
            self._proc_names = {}
            reason_code = getattr(self.procmon, "reason_code", "") or ""
            reason_key = {
                "no_psutil": "proc.reason.no_psutil",
                "flatpak": "proc.reason.flatpak",
                "no_pids": "proc.reason.no_pids",
                "no_permission": "proc.reason.no_permission",
                "other": "proc.reason.other",
            }.get(reason_code)
            self.process_info.set_text(t(reason_key) if reason_key else t("proc.unavailable"))
            return

        all_samples = self.procmon.sample(discharge_w, limit=None, include_idle=True)
        sample_time = time.monotonic()
        for sample in all_samples:
            self._process_history.add(
                sample,
                self.thermal_reading.temperature_c if self.thermal_reading else None,
                timestamp=sample_time,
            )
        self._process_history.prune(sample_time)
        samples = [sample for sample in all_samples if sample.cpu_percent > 0.0][:8]
        self._refresh_process_detail()
        self._clear_process_list()
        self._proc_cpu = {int(s.pid): float(s.cpu_percent or 0.0) for s in samples}
        self._proc_names = {int(s.pid): str(s.name or s.pid) for s in samples}
        if not all_samples:
            # Could be first sample after prime
            self.process_info.set_text(t("proc.sampling"))
            return
        self.process_info.set_text(t("proc.estimated_note"))
        if not samples:
            self.process_info.set_text(t("proc.empty"))
            return
        for s in samples:
            row = Adw.ActionRow()
            row.set_title(s.name)
            cpu = f"{s.cpu_percent:.1f}".replace(".", decimal_point())
            if s.estimated_watts is not None:
                power = t(
                    "proc.estimated_power",
                    watts=_fmt_watts_plain(s.estimated_watts),
                )
            else:
                power = t("proc.no_watts")
            row.set_subtitle(t("proc.row_metrics", cpu=cpu, power=power))
            row.set_activatable(True)
            row.connect("activated", self._show_process_details, s.identity)

            # action menu button
            menu = Gio.Menu()
            menu.append(t("proc.close"), f"win.proc-term::{s.pid}:{s.cpu_percent:.2f}")
            menu.append(t("proc.force"), f"win.proc-kill::{s.pid}:{s.cpu_percent:.2f}")
            btn = Gtk.MenuButton(icon_name="view-more-symbolic")
            btn.set_menu_model(menu)
            btn.set_valign(Gtk.Align.CENTER)
            btn.add_css_class("flat")
            row.add_suffix(btn)
            self.process_list.append(row)

        # Install actions on window (idempotent)
        self._ensure_process_actions()

    def _show_process_details(self, _row: Adw.ActionRow, identity: ProcessIdentity) -> None:
        if self._process_detail_dialog is not None:
            self._process_detail_dialog.present()
            return

        pid = identity[0]
        name = self._proc_names.get(pid, str(pid))
        dialog = Gtk.Window()
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_title(name)
        dialog.set_default_size(660, 700)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle.new(name, t("proc.detail.pid", pid=pid))
        )
        close_button = Gtk.Button(label=t("dialog.close"))
        close_button.connect("clicked", lambda *_: dialog.close())
        header.pack_end(close_button)
        root.append(header)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        content.set_margin_top(12)
        content.set_margin_bottom(16)
        content.set_margin_start(16)
        content.set_margin_end(16)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(content)
        root.append(scroll)

        for key in ("proc.detail.history_note", "proc.detail.disclaimer"):
            note = Gtk.Label(label=t(key), xalign=0)
            note.set_wrap(True)
            note.add_css_class("dim")
            content.append(note)

        self._process_detail_key = identity
        self._process_detail_dialog = dialog
        self._process_detail_charts = []
        self._process_detail_temp_delta = Gtk.Label(label="", xalign=0)
        self._process_detail_temp_delta.set_wrap(True)
        self._process_detail_temp_delta.add_css_class("dim")
        content.append(self._process_detail_temp_delta)
        for metric, title_key in (
            ("cpu", "proc.detail.cpu"),
            ("watts", "proc.detail.power"),
            ("temperature", "proc.detail.temperature"),
        ):
            if metric == "temperature":
                sensor = (
                    self.thermal_reading.name
                    if self.thermal_reading
                    else t("thermal.unavailable")
                )
                title_text = t(title_key, sensor=sensor)
            else:
                title_text = t(title_key)
            title = Gtk.Label(label=title_text, xalign=0)
            title.add_css_class("section-title")
            content.append(title)
            chart = Gtk.DrawingArea()
            chart.set_content_height(120)
            chart.set_hexpand(True)
            chart.set_draw_func(self._draw_process_chart, (identity, metric))
            content.append(chart)
            self._process_detail_charts.append(chart)

        def on_close(_window: Gtk.Window) -> bool:
            self._process_detail_dialog = None
            self._process_detail_key = None
            self._process_detail_charts = []
            self._process_detail_temp_delta = None
            return False

        dialog.connect("close-request", on_close)
        dialog.set_child(root)
        dialog.present()
        self._refresh_process_detail()

    def _refresh_process_detail(self) -> None:
        if self._process_detail_dialog is None:
            return
        if self._process_detail_key and self._process_detail_temp_delta:
            points = self._process_history.get(self._process_detail_key)
            temperatures = [
                point.system_temperature_c
                for point in points
                if point.system_temperature_c is not None
            ]
            if len(temperatures) >= 2:
                delta = temperatures[-1] - temperatures[0]
                delta_text = f"{delta:+.1f}".replace(".", decimal_point())
                self._process_detail_temp_delta.set_text(
                    t("proc.detail.temp_delta", delta=delta_text)
                )
            else:
                self._process_detail_temp_delta.set_text(
                    t("proc.detail.temp_delta_waiting")
                )
        for chart in self._process_detail_charts:
            chart.queue_draw()

    def _draw_process_chart(
        self,
        _area: Gtk.DrawingArea,
        cr,
        width: int,
        height: int,
        user_data: tuple[ProcessIdentity, str],
    ) -> None:
        identity, metric = user_data
        now = time.monotonic()
        cutoff = now - 300.0
        points = self._process_history.get(identity, now)
        series: list[tuple[float, float]] = []
        for point in points:
            if point.timestamp < cutoff:
                continue
            value = {
                "cpu": point.cpu_percent,
                "watts": point.estimated_watts,
                "temperature": point.system_temperature_c,
            }[metric]
            if value is not None and math.isfinite(value):
                series.append((point.timestamp, value))

        left, right, top, bottom = 48.0, max(50.0, width - 12.0), 12.0, max(30.0, height - 23.0)
        plot_width = max(1.0, right - left)
        plot_height = max(1.0, bottom - top)
        cr.set_font_size(10)

        if not series:
            cr.set_source_rgb(0.55, 0.57, 0.60)
            message = (
                t("proc.detail.temperature_unavailable")
                if metric == "temperature"
                else (
                    t("proc.detail.no_power")
                    if metric == "watts"
                    else t("proc.detail.chart_waiting")
                )
            )
            cr.move_to(left, top + 20)
            cr.show_text(message)
            return

        values = [value for _, value in series]
        if metric == "cpu":
            minimum, maximum = 0.0, max(100.0, math.ceil(max(values) / 10.0) * 10.0)
        elif metric == "temperature":
            minimum = max(0.0, math.floor(min(values) - 2.0))
            maximum = math.ceil(max(values) + 2.0)
            if maximum <= minimum:
                maximum = minimum + 1.0
        else:
            minimum = 0.0
            maximum = max(1.0, math.ceil(max(values) * 1.15))

        cr.set_line_width(1)
        cr.set_source_rgb(0.34, 0.36, 0.39)
        for fraction in (0.0, 0.5, 1.0):
            y = bottom - fraction * plot_height
            cr.move_to(left, y)
            cr.line_to(right, y)
            cr.stroke()
            label = f"{minimum + fraction * (maximum - minimum):.0f}"
            cr.move_to(4, y + 3)
            cr.show_text(label)

        cr.set_source_rgb(0.55, 0.57, 0.60)
        cr.move_to(left, height - 4)
        cr.show_text(t("proc.detail.time_5m"))
        cr.move_to(max(left + 10, right - 28), height - 4)
        cr.show_text(t("proc.detail.time_now"))

        colors = {
            "cpu": (0.36, 0.62, 0.95),
            "watts": (0.91, 0.65, 0.16),
            "temperature": (0.91, 0.36, 0.35),
        }
        cr.set_source_rgb(*colors[metric])
        cr.set_line_width(2)
        started = False
        for timestamp, value in series:
            x_fraction = min(max((timestamp - cutoff) / 300.0, 0.0), 1.0)
            y_fraction = min(max((value - minimum) / (maximum - minimum), 0.0), 1.0)
            x = left + x_fraction * plot_width
            y = bottom - y_fraction * plot_height
            if started:
                cr.line_to(x, y)
            else:
                cr.move_to(x, y)
                started = True
        cr.stroke()

    def _ensure_process_actions(self) -> None:
        if getattr(self, "_proc_actions_installed", False):
            return
        act_term = Gio.SimpleAction.new("proc-term", GLib.VariantType.new("s"))
        act_term.connect("activate", self._on_proc_action, "term")
        self.add_action(act_term)
        act_kill = Gio.SimpleAction.new("proc-kill", GLib.VariantType.new("s"))
        act_kill.connect("activate", self._on_proc_action, "kill")
        self.add_action(act_kill)
        self._proc_actions_installed = True

    def _on_proc_action(self, _action, param, kind: str) -> None:
        if param is None:
            return
        try:
            raw = str(param.unpack())
            parts = raw.split(":", 1)
            pid = int(parts[0])
            cpu = float(parts[1]) if len(parts) > 1 else float(self._proc_cpu.get(pid, 0.0))
        except Exception:
            return
        # Find process name for dialog
        name = self._proc_names.get(pid) or str(pid)
        if name == str(pid):
            try:
                import psutil
                name = psutil.Process(pid).name()
            except Exception:
                pass
        cpu_str = f"{max(0.0, cpu):.1f}".replace(".", decimal_point())
        if kind == "kill":
            title = t("proc.confirm_title")
            body = t("proc.confirm_force_body", name=name, pid=pid, cpu=cpu_str)
            confirm = t("proc.force")
        else:
            title = t("proc.confirm_title")
            body = t("proc.confirm_body", name=name, pid=pid, cpu=cpu_str)
            confirm = t("proc.close")

        dialog = Adw.MessageDialog(transient_for=self, heading=title, body=body)
        dialog.add_response("cancel", t("proc.cancel"))
        dialog.add_response("ok", confirm)
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        def on_resp(dlg, response):
            if response != "ok":
                return
            if kind == "kill":
                ok, _msg = self.procmon.kill(pid)
            else:
                ok, _msg = self.procmon.terminate(pid)
            if ok:
                self.toast(t("proc.toast_killed" if kind == "kill" else "proc.toast_terminated", pid=pid))
            else:
                self.toast(t("proc.toast_failed", name=name, pid=pid))
            # refresh process list soon
            def _refresh_later():
                if not self._closing:
                    self._render_processes()
                return False
            GLib.timeout_add(800, _refresh_later)
        dialog.connect("response", on_resp)
        dialog.present()


class GuardiaApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.connect("shutdown", self._on_shutdown)

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = GuardiaWindow(self)
        win.present()

    def _on_shutdown(self, *_args) -> None:
        for win in self.get_windows():
            if isinstance(win, GuardiaWindow):
                win._closing = True
                win._remove_timers()


def main(argv: Optional[list[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(levelname)s: %(message)s")
    # Make sure we use system theme (Adw does by default). No forced dark.
    app = GuardiaApp()
    return app.run(argv or sys.argv)
