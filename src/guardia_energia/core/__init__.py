"""Core modules for Energy Guardian (i18n-free)."""

from .battery import DeviceInfo, SystemSnapshot, UPowerClient, health_code, health_label, format_duration
from .power import PowerProfilesClient
from .processes import ProcessMonitor, ProcessSample
from .ultra import UltraStatus, get_status as ultra_get_status, toggle as ultra_toggle

__all__ = [
    "DeviceInfo",
    "SystemSnapshot",
    "UPowerClient",
    "PowerProfilesClient",
    "ProcessMonitor",
    "ProcessSample",
    "UltraStatus",
    "ultra_get_status",
    "ultra_toggle",
    "health_code",
    "health_label",
    "format_duration",
]
