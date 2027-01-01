import tempfile
import unittest
from pathlib import Path

from guardia_energia.core.thermal import (
    read_primary_temperature,
    read_thermal_sensors,
)


class TestThermalSensors(unittest.TestCase):
    def test_reads_hwmon_and_thermal_zone_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            hwmon = root / "class" / "hwmon" / "hwmon0"
            hwmon.mkdir(parents=True)
            (hwmon / "name").write_text("coretemp", encoding="utf-8")
            (hwmon / "temp1_input").write_text("72000", encoding="utf-8")
            (hwmon / "temp1_label").write_text("Package id 0", encoding="utf-8")
            zone = root / "class" / "thermal" / "thermal_zone0"
            zone.mkdir(parents=True)
            (zone / "type").write_text("x86_pkg_temp", encoding="utf-8")
            (zone / "temp").write_text("68000", encoding="utf-8")

            readings = read_thermal_sensors(str(root))

        self.assertEqual(len(readings), 2)
        self.assertAlmostEqual(readings[0].temperature_c, 72.0)

    def test_primary_prefers_cpu_package_over_hotter_non_cpu_sensor(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            hwmon = root / "class" / "hwmon"
            cpu = hwmon / "hwmon0"
            cpu.mkdir(parents=True)
            (cpu / "name").write_text("coretemp", encoding="utf-8")
            (cpu / "temp1_input").write_text("68000", encoding="utf-8")
            (cpu / "temp1_label").write_text("Package id 0", encoding="utf-8")
            drive = hwmon / "hwmon1"
            drive.mkdir()
            (drive / "name").write_text("nvme", encoding="utf-8")
            (drive / "temp1_input").write_text("85000", encoding="utf-8")

            reading = read_primary_temperature(str(root))

        self.assertIsNotNone(reading)
        self.assertIn("Package", reading.name)
        self.assertAlmostEqual(reading.temperature_c, 68.0)

    def test_missing_or_invalid_sensors_return_no_reading(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            hwmon = root / "class" / "hwmon" / "hwmon0"
            hwmon.mkdir(parents=True)
            (hwmon / "name").write_text("coretemp", encoding="utf-8")
            (hwmon / "temp1_input").write_text("not-a-number", encoding="utf-8")

            self.assertEqual(read_thermal_sensors(str(root)), [])
            self.assertIsNone(read_primary_temperature(str(root)))


if __name__ == "__main__":
    unittest.main()
