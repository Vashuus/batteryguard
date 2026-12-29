"""Power profiles (power-profiles-daemon) via D-Bus."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from gi.repository import Gio, GLib

log = logging.getLogger(__name__)

BUS_NAME = "net.hadess.PowerProfiles"
OBJ_PATH = "/net/hadess/PowerProfiles"
IFACE = "net.hadess.PowerProfiles"
# Alias seen on some systems
BUS_NAME_ALT = "org.freedesktop.UPower.PowerProfiles"

PROFILE_PERFORMANCE = "performance"
PROFILE_BALANCED = "balanced"
PROFILE_SAVER = "power-saver"

# Canonical order
PROFILES = [PROFILE_PERFORMANCE, PROFILE_BALANCED, PROFILE_SAVER]


@dataclass
class PowerProfilesState:
    available: bool = False
    active_profile: str = ""
    profiles: List[str] = field(default_factory=list)
    performance_degraded: str = ""
    error: str = ""

    @property
    def active(self) -> str:
        """Compatibilidad con consumidores que leen `state.active`."""
        return self.active_profile


class PowerProfilesClient:
    def __init__(self) -> None:
        self._bus: Optional[Gio.DBusConnection] = None
        self._proxy: Optional[Gio.DBusProxy] = None
        self._bus_name: str = BUS_NAME

    def _ensure_bus(self) -> Optional[Gio.DBusConnection]:
        if self._bus is not None:
            return self._bus
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except Exception as e:
            log.warning("No system bus (power profiles): %s", e)
            self._bus = None
        return self._bus

    def _get_proxy(self) -> Optional[Gio.DBusProxy]:
        if self._proxy is not None:
            return self._proxy
        bus = self._ensure_bus()
        if bus is None:
            return None
        for name in (BUS_NAME, BUS_NAME_ALT):
            try:
                proxy = Gio.DBusProxy.new_sync(
                    bus,
                    Gio.DBusProxyFlags.DO_NOT_CONNECT_SIGNALS | Gio.DBusProxyFlags.DO_NOT_AUTO_START,
                    None,
                    name,
                    OBJ_PATH,
                    IFACE,
                    None,
                )
                # force a property read to validate
                proxy.get_cached_property("ActiveProfile")
                self._proxy = proxy
                self._bus_name = name
                return proxy
            except Exception:
                continue
        # last try: auto start off but normal
        try:
            proxy = Gio.DBusProxy.new_sync(bus, Gio.DBusProxyFlags.NONE, None, BUS_NAME, OBJ_PATH, IFACE, None)
            self._proxy = proxy
            self._bus_name = BUS_NAME
            return proxy
        except Exception as e:
            log.info("PowerProfiles unavailable: %s", e)
            return None

    def _read_prop(self, name: str):
        proxy = self._get_proxy()
        if proxy is None:
            return None
        try:
            v = proxy.get_cached_property(name)
            if v is None:
                # try fetch
                res = proxy.call_sync(
                    "org.freedesktop.DBus.Properties.Get",
                    GLib.Variant("(ss)", (IFACE, name)),
                    Gio.DBusCallFlags.NONE,
                    1500,
                    None,
                )
                v = res.unpack()[0]
            return v
        except Exception:
            return None

    @staticmethod
    def _unpack(value):
        if isinstance(value, GLib.Variant):
            return value.unpack()
        return value

    def _get_all_props(self) -> tuple[Optional[str], dict]:
        """Lee propiedades frescas con GetAll en cada llamada (sin caché)."""
        bus = self._ensure_bus()
        if bus is None:
            return None, {}
        for name in (BUS_NAME, BUS_NAME_ALT):
            try:
                res = bus.call_sync(
                    name,
                    OBJ_PATH,
                    "org.freedesktop.DBus.Properties",
                    "GetAll",
                    GLib.Variant("(s)", (IFACE,)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    1500,
                    None,
                )
                props = self._unpack(res.unpack()[0]) or {}
                self._bus_name = name
                return name, {k: self._unpack(v) for k, v in props.items()}
            except Exception as e:
                log.debug("Could not read properties from %s: %s", name, e)
        return None, {}

    def get_state(self) -> PowerProfilesState:
        name, props = self._get_all_props()
        if name is None:
            return PowerProfilesState(available=False, error="unavailable")
        try:
            active = str(props.get("ActiveProfile") or "")
            profiles_raw = props.get("Profiles") or []
            profiles: List[str] = []
            for item in profiles_raw:
                # aa{sv} -> list of dicts
                if isinstance(item, dict):
                    p = self._unpack(item.get("Profile"))
                    if p:
                        profiles.append(str(p))
                elif isinstance(item, str):
                    profiles.append(item)
            # keep canonical order, include unknowns at end
            ordered = [p for p in PROFILES if p in profiles]
            for p in profiles:
                if p not in ordered:
                    ordered.append(p)
            if not ordered:
                ordered = PROFILES.copy()
            degraded = str(props.get("PerformanceDegraded") or "")
            return PowerProfilesState(
                available=True,
                active_profile=active,
                profiles=ordered,
                performance_degraded=degraded,
            )
        except Exception as e:
            log.warning("PowerProfiles read failed: %s", e)
            return PowerProfilesState(available=False, error=str(e))

    def set_profile(self, profile: str) -> tuple[bool, str]:
        bus = self._ensure_bus()
        if bus is None:
            return False, "unavailable"
        names = [self._bus_name] if self._bus_name else []
        for name in (BUS_NAME, BUS_NAME_ALT):
            if name not in names:
                names.append(name)
        last_err = "unavailable"
        for name in names:
            try:
                # Set ActiveProfile property via org.freedesktop.DBus.Properties.Set
                bus.call_sync(
                    name,
                    OBJ_PATH,
                    "org.freedesktop.DBus.Properties",
                    "Set",
                    GLib.Variant("(ssv)", (IFACE, "ActiveProfile", GLib.Variant("s", profile))),
                    None,
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
                self._bus_name = name
                return True, ""
            except Exception as e:
                last_err = str(e)
                log.debug("Set profile via %s failed: %s", name, e)
        log.warning("Set profile failed: %s", last_err)
        return False, last_err
