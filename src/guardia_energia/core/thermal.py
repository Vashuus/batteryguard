"""Read available Linux thermal sensors from sysfs."""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class ThermalReading:
    name: str
    temperature_c: float
    source: str


def _read_text(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def _temperature_c(path: Path) -> Optional[float]:
    raw = _read_text(path)
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    temperature = value / 1000.0 if abs(value) >= 1000.0 else value
    return temperature if -20.0 <= temperature <= 150.0 else None


def read_thermal_sensors(sys_root: str = "/sys") -> list[ThermalReading]:
    root = Path(sys_root)
    readings: list[ThermalReading] = []

    for hwmon in sorted((root / "class" / "hwmon").glob("hwmon*")):
        chip_name = _read_text(hwmon / "name") or hwmon.name
        for input_path in sorted(hwmon.glob("temp*_input")):
            temperature = _temperature_c(input_path)
            if temperature is None:
                continue
            label = _read_text(hwmon / f"{input_path.name.removesuffix('_input')}_label")
            sensor_name = label or chip_name
            readings.append(
                ThermalReading(
                    name=f"{chip_name} {sensor_name}".strip(),
                    temperature_c=temperature,
                    source=f"{hwmon.name}/{input_path.name}",
                )
            )

    for zone in sorted((root / "class" / "thermal").glob("thermal_zone*")):
        temperature = _temperature_c(zone / "temp")
        if temperature is None:
            continue
        name = _read_text(zone / "type") or zone.name
        readings.append(
            ThermalReading(
                name=name,
                temperature_c=temperature,
                source=f"{zone.name}/temp",
            )
        )

    return readings


def select_primary_temperature(readings: list[ThermalReading]) -> Optional[ThermalReading]:
    candidates = [
        reading for reading in readings
        if "battery" not in reading.name.lower()
    ]
    if not candidates:
        return None

    def rank(reading: ThermalReading) -> tuple[int, float]:
        name = reading.name.lower()
        if any(token in name for token in ("package", "tctl", "tdie", "x86_pkg_temp")):
            priority = 3
        elif "cpu" in name:
            priority = 2
        elif "core" in name:
            priority = 1
        else:
            priority = 0
        return priority, reading.temperature_c

    return max(candidates, key=rank)


def read_primary_temperature(sys_root: str = "/sys") -> Optional[ThermalReading]:
    return select_primary_temperature(read_thermal_sensors(sys_root))
