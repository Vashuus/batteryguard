"""Battery and energy reading via UPower (D-Bus) with sysfs fallback.

Primary source: UPower on the system bus (portable, no UPowerGlib typelib).
Fallback: /sys/class/power_supply for thresholds and charge-based cases.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

import gi

gi.require_version("GLib", "2.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

log = logging.getLogger(__name__)

UPOWER_BUS = "org.freedesktop.UPower"
UPOWER_PATH = "/org/freedesktop/UPower"
UPOWER_IFACE = "org.freedesktop.UPower"
DEVICE_IFACE = "org.freedesktop.UPower.Device"
PROPS_IFACE = "org.freedesktop.DBus.Properties"

# UPower enums
DEV_BATTERY = 2
DEV_LINE_POWER = 1
STATE_CHARGING = 1
STATE_DISCHARGING = 2
STATE_EMPTY = 3
STATE_FULLY_CHARGED = 4
STATE_PENDING_CHARGE = 5
STATE_PENDING_DISCHARGE = 6

# State/tech codes are mapped in UI i18n layer.
STATE_CODES = {0: "unknown", 1: "charging", 2: "discharging", 3: "empty", 4: "full", 5: "pending_charge", 6: "pending_discharge"}
TECH_CODES = {0: "unknown", 1: "lithium_ion", 2: "lithium_polymer", 3: "lithium_iron_phosphate", 4: "lead_acid", 5: "nickel_cadmium", 6: "nickel_metal_hydride"}

SYSFS_PS = "/sys/class/power_supply"

# Mapeos de valores sysfs a enums de UPower (best-effort)
SYSFS_STATUS_CODES = {
    "charging": STATE_CHARGING,
    "discharging": STATE_DISCHARGING,
    "empty": STATE_EMPTY,
    "full": STATE_FULLY_CHARGED,
    "pending charge": STATE_PENDING_CHARGE,
    "pending discharge": STATE_PENDING_DISCHARGE,
}
SYSFS_TECH_CODES = {
    "li ion": 1, "lithium ion": 1, "liion": 1,
    "li polymer": 2, "lithium polymer": 2, "lipolymer": 2, "lipo": 2,
    "life po4": 3, "lifepo4": 3, "lithium iron phosphate": 3,
    "lead acid": 4, "pb ac": 4, "pbac": 4,
    "ni cd": 5, "nicd": 5, "nickel cadmium": 5,
    "ni mh": 6, "nimh": 6, "nickel metal hydride": 6,
}


def _sysfs_tech_code(raw: Optional[str]) -> int:
    if not raw:
        return 0
    key = " ".join(raw.strip().lower().replace("_", " ").replace("-", " ").split())
    return SYSFS_TECH_CODES.get(key, 0)


def _variant_unpack(value: Any) -> Any:
    """Desempaqueta GLib.Variant recursivamente a tipos Python."""
    if isinstance(value, GLib.Variant):
        # a{sv} / dicts
        if value.get_type_string().startswith("a{"):
            out = {}
            # value.unpack() works in pygobject but be defensive
            try:
                unpacked = value.unpack()
            except Exception:
                unpacked = {}
            for k, v in (unpacked or {}).items():
                out[k] = _variant_unpack(v)
            return out
        try:
            unpacked = value.unpack()
        except Exception:
            return None
        if isinstance(unpacked, dict):
            return {k: _variant_unpack(v) for k, v in unpacked.items()}
        if isinstance(unpacked, (list, tuple)):
            return [_variant_unpack(v) for v in unpacked]
        return unpacked
    if isinstance(value, dict):
        return {k: _variant_unpack(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_variant_unpack(v) for v in value]
    return value


def _as_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _as_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    return bool(value)


def _read_sysfs(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return None


def _read_sysfs_int(path: str) -> Optional[int]:
    raw = _read_sysfs(path)
    if raw is None or raw == "":
        return None
    try:
        # some files contain negative values like -1
        return int(float(raw))
    except Exception:
        return None


def _read_sysfs_float(path: str) -> Optional[float]:
    raw = _read_sysfs(path)
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except Exception:
        return None


def _sysfs_bool(path: str, default: bool = False) -> bool:
    raw = _read_sysfs(path)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip().lower()
    if val in ("1", "yes", "true", "on"):
        return True
    if val in ("0", "no", "false", "off"):
        return False
    return default


@dataclass
class DeviceInfo:
    object_path: str
    kind: int = 0
    power_supply: bool = False
    present: bool = False
    state: int = 0
    percentage: float = 0.0
    energy: float = 0.0
    energy_full: float = 0.0
    energy_full_design: float = 0.0
    energy_rate: float = 0.0
    energy_rate_source: str = "upower"
    voltage: float = 0.0
    temperature: float = 0.0
    time_to_empty: int = 0
    time_to_full: int = 0
    capacity: float = 0.0  # health % (full/design)
    charge_cycles: int = -1
    technology: int = 0
    model: str = ""
    vendor: str = ""
    serial: str = ""
    native_path: str = ""
    charge_start_threshold: Optional[int] = None
    charge_end_threshold: Optional[int] = None
    charge_threshold_supported: bool = False
    online: bool = False
    icon_name: str = ""
    update_time: int = 0
    warning_level: int = 0
    battery_level: int = 0
    # sysfs-sourced extras
    sysfs_name: str = ""
    sysfs_start_threshold: Optional[int] = None
    sysfs_end_threshold: Optional[int] = None
    sysfs_health: Optional[str] = None
    sysfs_capacity_level: Optional[str] = None
    voltage_min_design: Optional[float] = None
    charge_now_uah: Optional[float] = None
    charge_full_uah: Optional[float] = None
    charge_full_design_uah: Optional[float] = None
    current_now_ua: Optional[float] = None
    raw_props: dict = field(default_factory=dict)

    @property
    def is_battery(self) -> bool:
        return self.kind == DEV_BATTERY and self.power_supply

    @property
    def is_line_power(self) -> bool:
        return self.kind == DEV_LINE_POWER

    @property
    def state_code(self) -> str:
        return STATE_CODES.get(self.state, "unknown")

    @property
    def technology_code(self) -> str:
        return TECH_CODES.get(self.technology, "unknown")

    @property
    def technology_label(self) -> str:
        """Neutral technology code; UI localizes via i18n `tech.<code>`."""
        return self.technology_code

    @property
    def health_percent(self) -> Optional[float]:
        # Prefer UPower Capacity (health) when plausible.
        cap = _as_float(self.capacity)
        if cap and 0 < cap <= 200:
            return cap
        # Fallback: compute from full/full_design
        if self.energy_full_design and self.energy_full_design > 0:
            return (self.energy_full / self.energy_full_design) * 100.0
        # charge-based sysfs fallback
        if self.charge_full_uah and self.charge_full_design_uah and self.charge_full_design_uah > 0:
            return (self.charge_full_uah / self.charge_full_design_uah) * 100.0
        return None

    def effective_thresholds(self) -> tuple[Optional[int], Optional[int]]:
        """Prefiere sysfs sobre UPower cuando está disponible."""
        start = self.sysfs_start_threshold if self.sysfs_start_threshold is not None else self.charge_start_threshold
        end = self.sysfs_end_threshold if self.sysfs_end_threshold is not None else self.charge_end_threshold
        # UPower reports 0 when unsupported/unset in some cases; treat 0,0 as unknown
        if start == 0 and end == 0 and not (self.sysfs_start_threshold or self.sysfs_end_threshold):
            return (None, None)
        return (start, end)


@dataclass
class SystemSnapshot:
    has_battery: bool
    on_ac: bool
    lid_present: bool
    display: Optional[DeviceInfo]
    batteries: list[DeviceInfo]
    line_powers: list[DeviceInfo]
    daemon_version: str = ""
    warning: str = ""


class UPowerClient:
    """Cliente mínimo de UPower por D-Bus (sin dependencias de typelib UPower)."""

    def __init__(self) -> None:
        self.bus: Optional[Gio.DBusConnection] = None
        self._connect()

    def _connect(self) -> None:
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except Exception as e:
            log.warning("Could not connect to the system bus: %s", e)
            self.bus = None

    def available(self) -> bool:
        return self.bus is not None

    def _call(self, path: str, iface: str, method: str, params: GLib.Variant | None = None,
              signature: str | None = None) -> Any:
        if self.bus is None:
            self._connect()
        if self.bus is None:
            return None
        try:
            # gdbus call style via Gio
            if params is None:
                params = GLib.Variant("()", ())
            res = self.bus.call_sync(
                UPOWER_BUS,
                path,
                iface,
                method,
                params,
                None,
                Gio.DBusCallFlags.NONE,
                2000,
                None,
            )
            return res
        except Exception as e:
            log.debug("DBus call falló %s %s.%s: %s", path, iface, method, e)
            return None

    def _get_all_props(self, path: str, iface: str) -> dict:
        res = self._call(path, PROPS_IFACE, "GetAll", GLib.Variant("(s)", (iface,)))
        if res is None:
            return {}
        try:
            # (a{sv},)
            props = res.unpack()[0]
            return _variant_unpack(props) or {}
        except Exception as e:
            log.debug("Could not unpack props of %s: %s", path, e)
            return {}

    def _get_prop(self, path: str, iface: str, prop: str) -> Any:
        res = self._call(path, PROPS_IFACE, "Get", GLib.Variant("(ss)", (iface, prop)))
        if res is None:
            return None
        try:
            # (v,)
            return _variant_unpack(res.unpack()[0])
        except Exception:
            return None

    def enumerate_devices(self) -> list[str]:
        res = self._call(UPOWER_PATH, UPOWER_IFACE, "EnumerateDevices")
        if res is None:
            return []
        try:
            return list(res.unpack()[0] or [])
        except Exception:
            return []

    def get_display_device_path(self) -> Optional[str]:
        res = self._call(UPOWER_PATH, UPOWER_IFACE, "GetDisplayDevice")
        if res is None:
            return None
        try:
            path = res.unpack()[0]
            if isinstance(path, str) and path and path != "/":
                return path
            return None
        except Exception:
            return None

    def root_props(self) -> dict:
        props = self._get_all_props(UPOWER_PATH, UPOWER_IFACE)
        return props

    def device_props(self, path: str) -> dict:
        return self._get_all_props(path, DEVICE_IFACE)

    def read_device(self, path: str) -> DeviceInfo:
        p = self.device_props(path)
        dev = DeviceInfo(
            object_path=path,
            kind=_as_int(p.get("Type"), 0) or 0,
            power_supply=_as_bool(p.get("PowerSupply"), False),
            present=_as_bool(p.get("IsPresent"), False),
            state=_as_int(p.get("State"), 0) or 0,
            percentage=_as_float(p.get("Percentage"), 0.0) or 0.0,
            energy=_as_float(p.get("Energy"), 0.0) or 0.0,
            energy_full=_as_float(p.get("EnergyFull"), 0.0) or 0.0,
            energy_full_design=_as_float(p.get("EnergyFullDesign"), 0.0) or 0.0,
            energy_rate=_as_float(p.get("EnergyRate"), 0.0) or 0.0,
            voltage=_as_float(p.get("Voltage"), 0.0) or 0.0,
            temperature=_as_float(p.get("Temperature"), 0.0) or 0.0,
            time_to_empty=_as_int(p.get("TimeToEmpty"), 0) or 0,
            time_to_full=_as_int(p.get("TimeToFull"), 0) or 0,
            capacity=_as_float(p.get("Capacity"), 0.0) or 0.0,
            charge_cycles=_as_int(p.get("ChargeCycles"), -1) if p.get("ChargeCycles") is not None else -1,
            technology=_as_int(p.get("Technology"), 0) or 0,
            model=str(p.get("Model") or ""),
            vendor=str(p.get("Vendor") or ""),
            serial=str(p.get("Serial") or ""),
            native_path=str(p.get("NativePath") or ""),
            charge_start_threshold=_as_int(p.get("ChargeStartThreshold")),
            charge_end_threshold=_as_int(p.get("ChargeEndThreshold")),
            charge_threshold_supported=_as_bool(p.get("ChargeThresholdSupported"), False),
            online=_as_bool(p.get("Online"), False),
            icon_name=str(p.get("IconName") or ""),
            update_time=_as_int(p.get("UpdateTime"), 0) or 0,
            warning_level=_as_int(p.get("WarningLevel"), 0) or 0,
            battery_level=_as_int(p.get("BatteryLevel"), 0) or 0,
            raw_props=p,
        )
        self._enrich_from_sysfs(dev)
        return dev

    def _enrich_from_sysfs(self, dev: DeviceInfo) -> None:
        """Completa datos desde sysfs (útil para umbrales y baterías charge-based)."""
        name = self._resolve_sysfs_name(dev)
        if not name:
            return
        dev.sysfs_name = name
        base = os.path.join(SYSFS_PS, name)
        # thresholds (preferidos por spec)
        dev.sysfs_start_threshold = _read_sysfs_int(os.path.join(base, "charge_control_start_threshold"))
        dev.sysfs_end_threshold = _read_sysfs_int(os.path.join(base, "charge_control_end_threshold"))
        dev.sysfs_health = _read_sysfs(os.path.join(base, "health"))
        dev.sysfs_capacity_level = _read_sysfs(os.path.join(base, "capacity_level"))
        # voltage min design
        vmin = _read_sysfs_float(os.path.join(base, "voltage_min_design"))
        if vmin is not None:
            # usually uV
            dev.voltage_min_design = vmin / 1_000_000.0 if vmin > 1000 else vmin
        # charge-based values (uAh/uA/uV)
        dev.charge_now_uah = _read_sysfs_float(os.path.join(base, "charge_now"))
        dev.charge_full_uah = _read_sysfs_float(os.path.join(base, "charge_full"))
        dev.charge_full_design_uah = _read_sysfs_float(os.path.join(base, "charge_full_design"))
        dev.current_now_ua = _read_sysfs_float(os.path.join(base, "current_now"))
        voltage_now_uv = _read_sysfs_float(os.path.join(base, "voltage_now"))
        if voltage_now_uv and voltage_now_uv > 0:
            dev.voltage = voltage_now_uv / 1_000_000.0
        # Fallback model/vendor/serial/tech/cycles from sysfs if missing
        if not dev.model:
            dev.model = _read_sysfs(os.path.join(base, "model_name")) or ""
        if not dev.vendor:
            dev.vendor = _read_sysfs(os.path.join(base, "manufacturer")) or ""
        if not dev.serial:
            dev.serial = _read_sysfs(os.path.join(base, "serial_number")) or ""
        if dev.charge_cycles in (None, -1):
            cc = _read_sysfs_int(os.path.join(base, "cycle_count"))
            if cc is not None:
                dev.charge_cycles = cc
        # If energy values are missing (charge-based not normalized by UPower in some edge cases),
        # compute from charge*voltage.
        if (not dev.energy_full or dev.energy_full <= 0) and dev.charge_full_uah and dev.voltage:
            dev.energy_full = (dev.charge_full_uah * (dev.voltage * 1_000_000.0)) / 1e12
        if (not dev.energy or dev.energy <= 0) and dev.charge_now_uah and dev.voltage:
            dev.energy = (dev.charge_now_uah * (dev.voltage * 1_000_000.0)) / 1e12
        if (not dev.energy_full_design or dev.energy_full_design <= 0) and dev.charge_full_design_uah and dev.voltage:
            dev.energy_full_design = (dev.charge_full_design_uah * (dev.voltage * 1_000_000.0)) / 1e12
        power_now_uw = _read_sysfs_float(os.path.join(base, "power_now"))

        direct_rate: Optional[float] = None
        direct_source = ""
        if power_now_uw is not None and abs(power_now_uw) > 50_000:
            direct_rate = abs(power_now_uw) / 1_000_000.0
            direct_source = "sysfs_power_now"
        elif dev.current_now_ua and voltage_now_uv:
            direct_rate = abs(dev.current_now_ua * voltage_now_uv) / 1e12
            direct_source = "sysfs_current_voltage"
        if direct_rate is not None and direct_rate > 0.05:
            dev.energy_rate = direct_rate
            dev.energy_rate_source = direct_source
            if dev.state == STATE_DISCHARGING and dev.energy > 0:
                dev.time_to_empty = max(int(dev.energy / direct_rate * 3600), 0)
            elif dev.state in (STATE_CHARGING, STATE_PENDING_CHARGE) and dev.energy_full > dev.energy:
                dev.time_to_full = max(int((dev.energy_full - dev.energy) / direct_rate * 3600), 0)

    def _resolve_sysfs_name(self, dev: DeviceInfo) -> Optional[str]:
        # native_path is often like /sys/devices/.../power_supply/BAT0
        native = (dev.native_path or "").strip()
        if native:
            base = os.path.basename(native)
            if base and os.path.isdir(os.path.join(SYSFS_PS, base)):
                return base
        # try to match by model/serial against sysfs BAT* entries
        try:
            entries = sorted(os.listdir(SYSFS_PS))
        except Exception:
            return None
        for name in entries:
            path = os.path.join(SYSFS_PS, name)
            typ = _read_sysfs(os.path.join(path, "type"))
            if (typ or "").lower() != "battery":
                continue
            # if only one battery, take it
            # also match by serial/model when possible
            serial = _read_sysfs(os.path.join(path, "serial_number")) or ""
            model = _read_sysfs(os.path.join(path, "model_name")) or ""
            if dev.serial and serial and dev.serial == serial:
                return name
            if dev.model and model and dev.model == model:
                return name
        # fallback: first BAT* battery
        for name in entries:
            path = os.path.join(SYSFS_PS, name)
            if name.upper().startswith("BAT") and (_read_sysfs(os.path.join(path, "type")) or "").lower() == "battery":
                return name
        return None

    def _read_sysfs_device(self, name: str) -> Optional[DeviceInfo]:
        """Construye un DeviceInfo desde /sys/class/power_supply/<name> (fallback)."""
        base = os.path.join(SYSFS_PS, name)
        typ = (_read_sysfs(os.path.join(base, "type")) or "").strip().lower()
        if typ == "battery":
            kind = DEV_BATTERY
        elif typ in ("mains", "ac", "usb", "usb ac", "wireless"):
            kind = DEV_LINE_POWER
        else:
            return None

        is_battery = kind == DEV_BATTERY
        present = _sysfs_bool(os.path.join(base, "present"), default=True) if is_battery else True
        status_raw = (_read_sysfs(os.path.join(base, "status")) or "").strip().lower()
        state = SYSFS_STATUS_CODES.get(status_raw, 0)
        online = _sysfs_bool(os.path.join(base, "online"), default=False) if not is_battery else False

        # sysfs: energy_* en uWh, charge_* en uAh, voltage_* en uV,
        # power_now en uW, current_now en uA, temp en decimas de grado.
        voltage_now_uv = _read_sysfs_float(os.path.join(base, "voltage_now"))
        voltage_uv = voltage_now_uv
        if voltage_uv is None:
            vmin_uv = _read_sysfs_float(os.path.join(base, "voltage_min_design"))
            voltage_uv = vmin_uv if (vmin_uv is not None and vmin_uv > 1000) else None
        voltage = voltage_uv / 1_000_000.0 if voltage_uv is not None else 0.0

        energy = _read_sysfs_float(os.path.join(base, "energy_now"))
        energy_full = _read_sysfs_float(os.path.join(base, "energy_full"))
        energy_full_design = _read_sysfs_float(os.path.join(base, "energy_full_design"))
        charge_now_uah = _read_sysfs_float(os.path.join(base, "charge_now"))
        charge_full_uah = _read_sysfs_float(os.path.join(base, "charge_full"))
        charge_full_design_uah = _read_sysfs_float(os.path.join(base, "charge_full_design"))

        if energy is not None:
            energy /= 1_000_000.0
        elif charge_now_uah is not None and voltage_uv is not None:
            energy = (charge_now_uah * voltage_uv) / 1e12
        if energy_full is not None:
            energy_full /= 1_000_000.0
        elif charge_full_uah is not None and voltage_uv is not None:
            energy_full = (charge_full_uah * voltage_uv) / 1e12
        if energy_full_design is not None:
            energy_full_design /= 1_000_000.0
        elif charge_full_design_uah is not None and voltage_uv is not None:
            energy_full_design = (charge_full_design_uah * voltage_uv) / 1e12

        power_uw = _read_sysfs_float(os.path.join(base, "power_now"))
        current_now_ua = _read_sysfs_float(os.path.join(base, "current_now"))
        if power_uw is not None and abs(power_uw) > 50_000:
            energy_rate = abs(power_uw) / 1_000_000.0
            energy_rate_source = "sysfs_power_now"
        elif current_now_ua is not None and voltage_now_uv is not None:
            energy_rate = abs(current_now_ua * voltage_now_uv) / 1e12
            energy_rate_source = "sysfs_current_voltage"
        else:
            energy_rate = 0.0
            energy_rate_source = "unavailable"

        percentage = 0.0
        if energy_full and energy_full > 0 and energy is not None:
            percentage = clamp((energy / energy_full) * 100.0, 0.0, 100.0)
        elif charge_full_uah and charge_full_uah > 0 and charge_now_uah is not None:
            percentage = clamp((charge_now_uah / charge_full_uah) * 100.0, 0.0, 100.0)

        capacity = 0.0
        if energy_full_design and energy_full_design > 0 and energy_full:
            capacity = (energy_full / energy_full_design) * 100.0
        elif charge_full_design_uah and charge_full_design_uah > 0 and charge_full_uah:
            capacity = (charge_full_uah / charge_full_design_uah) * 100.0

        time_to_empty = 0
        time_to_full = 0
        if energy_rate > 0.05 and energy is not None and energy_full:
            if state in (STATE_CHARGING, STATE_PENDING_CHARGE) and energy_full > energy:
                time_to_full = max(int((energy_full - energy) / energy_rate * 3600), 0)
            elif state == STATE_DISCHARGING and energy > 0:
                time_to_empty = max(int(energy / energy_rate * 3600), 0)

        temp_raw = _read_sysfs_int(os.path.join(base, "temp"))
        temperature = 0.0
        if temp_raw is not None:
            temperature = temp_raw / 10.0 if abs(temp_raw) > 100 else float(temp_raw)

        start = _read_sysfs_int(os.path.join(base, "charge_control_start_threshold"))
        end = _read_sysfs_int(os.path.join(base, "charge_control_end_threshold"))
        cycles = _read_sysfs_int(os.path.join(base, "cycle_count"))

        dev = DeviceInfo(
            object_path=f"{SYSFS_PS}/{name}",
            kind=kind,
            power_supply=True,
            present=present,
            state=state,
            percentage=percentage,
            energy=energy or 0.0,
            energy_full=energy_full or 0.0,
            energy_full_design=energy_full_design or 0.0,
            energy_rate=energy_rate,
            energy_rate_source=energy_rate_source,
            voltage=voltage,
            temperature=temperature,
            time_to_empty=time_to_empty,
            time_to_full=time_to_full,
            capacity=capacity,
            charge_cycles=cycles if cycles is not None else -1,
            technology=_sysfs_tech_code(_read_sysfs(os.path.join(base, "technology"))),
            model=_read_sysfs(os.path.join(base, "model_name")) or "",
            vendor=_read_sysfs(os.path.join(base, "manufacturer")) or "",
            serial=_read_sysfs(os.path.join(base, "serial_number")) or "",
            native_path=base,
            charge_start_threshold=start,
            charge_end_threshold=end,
            charge_threshold_supported=start is not None or end is not None,
            online=online,
        )
        self._enrich_from_sysfs(dev)
        return dev

    def _sysfs_snapshot(self) -> SystemSnapshot:
        """Fallback autónomo si UPower no está disponible o no aporta dispositivos."""
        batteries: list[DeviceInfo] = []
        line_powers: list[DeviceInfo] = []
        try:
            entries = sorted(os.listdir(SYSFS_PS))
        except Exception as e:
            log.debug("Could not list %s: %s", SYSFS_PS, e)
            return SystemSnapshot(
                has_battery=False, on_ac=True, lid_present=False,
                display=None, batteries=[], line_powers=[],
            )
        for name in entries:
            try:
                dev = self._read_sysfs_device(name)
            except Exception as e:
                log.debug("Could not read sysfs supply %s: %s", name, e)
                continue
            if dev is None:
                continue
            if dev.is_battery:
                batteries.append(dev)
            elif dev.is_line_power:
                line_powers.append(dev)

        present_bats = [b for b in batteries if b.present]
        if line_powers:
            on_ac = any(lp.online for lp in line_powers)
        else:
            on_ac = not (present_bats and all(b.state == STATE_DISCHARGING for b in present_bats))
        return SystemSnapshot(
            has_battery=bool(present_bats),
            on_ac=on_ac,
            lid_present=False,
            display=present_bats[0] if present_bats else None,
            batteries=batteries,
            line_powers=line_powers,
        )

    def snapshot(self) -> SystemSnapshot:
        if self.bus is None:
            self._connect()
        if self.bus is not None:
            try:
                return self._snapshot_upower()
            except Exception as e:
                log.debug("UPower snapshot failed, falling back to sysfs: %s", e)
        return self._sysfs_snapshot()

    def _snapshot_upower(self) -> SystemSnapshot:
        root = self.root_props()
        lid_present = _as_bool(root.get("LidIsPresent"), False)
        daemon_version = str(root.get("DaemonVersion") or "")
        on_battery = _as_bool(root.get("OnBattery"), False)

        device_paths = self.enumerate_devices()
        if not root or not device_paths:
            return self._sysfs_snapshot()
        devices: list[DeviceInfo] = []
        for p in device_paths:
            try:
                devices.append(self.read_device(p))
            except Exception as e:
                log.debug("Could not read device %s: %s", p, e)
        if not devices:
            return self._sysfs_snapshot()

        # Exclude DisplayDevice from the physical list by path
        display_path = self.get_display_device_path()
        display: Optional[DeviceInfo] = None
        if display_path:
            try:
                display = self.read_device(display_path)
            except Exception:
                # fallback: try to find it in enumerated list
                for d in devices:
                    if d.object_path == display_path:
                        display = d
                        break

        physical = [d for d in devices if not display_path or d.object_path != display_path]
        batteries = [d for d in physical if d.is_battery]
        line_powers = [d for d in physical if d.is_line_power]
        # Determine AC state: any line power online, else !on_battery
        on_ac = any(lp.online for lp in line_powers) if line_powers else (not on_battery)

        # "Laptop?" heuristic per spec
        has_battery = any(d.present for d in batteries) or lid_present

        return SystemSnapshot(
            has_battery=has_battery,
            on_ac=on_ac,
            lid_present=lid_present,
            display=display,
            batteries=batteries,
            line_powers=line_powers,
            daemon_version=daemon_version,
        )


def health_code(percent: Optional[float]) -> str:
    if percent is None:
        return "unknown"
    p = percent
    if p >= 90:
        return "excellent"
    if p >= 80:
        return "good"
    if p >= 70:
        return "ok"
    return "bad"


def health_label(percent: Optional[float]) -> tuple[str, str]:
    """Returns (health_code, css_class) for UI localization."""
    code = health_code(percent)
    return (code, f"health-{code}")


def format_duration(seconds: Optional[float]) -> str:
    """Neutral duration format (language-agnostic). UI may format localized strings."""
    if seconds is None or seconds <= 0:
        return "—"
    seconds = int(seconds)
    h = seconds // 3600
    m = (seconds % 3600) // 60
    if h <= 0:
        return f"{m}m"
    return f"{h}h {m:02d}m"


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))
