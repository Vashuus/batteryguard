import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from guardia_energia.core import battery as b


class TestBatteryHelpers(unittest.TestCase):
    def test_as_float(self):
        self.assertEqual(b._as_float("42.5"), 42.5)
        self.assertEqual(b._as_float(10), 10.0)
        self.assertIsNone(b._as_float(None))
        self.assertIsNone(b._as_float("bad"))
        self.assertEqual(b._as_float("bad", 7.5), 7.5)

    def test_as_int(self):
        self.assertEqual(b._as_int("75"), 75)
        self.assertEqual(b._as_int(42.9), 42)
        self.assertIsNone(b._as_int(None))
        self.assertIsNone(b._as_int("n/a"))
        self.assertEqual(b._as_int("n/a", -1), -1)

    def test_clamp(self):
        self.assertEqual(b.clamp(5, 0, 10), 5)
        self.assertEqual(b.clamp(-3, 0, 10), 0)
        self.assertEqual(b.clamp(99, 0, 10), 10)

    def test_format_duration(self):
        self.assertIsInstance(b.format_duration(0), str)
        self.assertIsInstance(b.format_duration(None), str)
        self.assertIn("5", b.format_duration(300))
        self.assertIn("1", b.format_duration(3661))

    def test_health_code(self):
        self.assertTrue(hasattr(b, "health_code"), "core.battery must expose health_code")
        self.assertEqual(b.health_code(95), "excellent")
        self.assertEqual(b.health_code(85), "good")
        self.assertEqual(b.health_code(75), "ok")
        self.assertEqual(b.health_code(50), "bad")
        self.assertEqual(b.health_code(None), "unknown")

    def test_health_label(self):
        self.assertTrue(hasattr(b, "health_label"), "core.battery must expose health_label")
        for pct in (None, 25, 75, 85, 95):
            label = b.health_label(pct)
            # Contract: health_label returns a neutral code or (code, css_class) for UI localization.
            if isinstance(label, tuple):
                self.assertEqual(len(label), 2)
                self.assertEqual(label[0], b.health_code(pct))
                self.assertIn(label[1], ("health-excellent", "health-good", "health-ok", "health-bad", "health-unknown"))
            else:
                self.assertEqual(label, b.health_code(pct))


class TestDeviceInfo(unittest.TestCase):
    def test_health_percent_from_capacity(self):
        d = b.DeviceInfo(object_path="/battery/BAT0", capacity=91.2)
        self.assertAlmostEqual(d.health_percent or 0.0, 91.2)

    def test_health_percent_from_energy_fallback(self):
        d = b.DeviceInfo(
            object_path="/battery/BAT0",
            capacity=0.0,
            energy_full=45.0,
            energy_full_design=50.0,
        )
        self.assertAlmostEqual(d.health_percent or 0.0, 90.0)

    def test_health_percent_from_charge_uah_fallback(self):
        d = b.DeviceInfo(
            object_path="/battery/BAT0",
            charge_full_uah=4000.0,
            charge_full_design_uah=5000.0,
        )
        self.assertAlmostEqual(d.health_percent or 0.0, 80.0)

    def test_health_percent_unknown(self):
        d = b.DeviceInfo(object_path="/battery/BAT0")
        self.assertIsNone(d.health_percent)

    def test_effective_thresholds_prefers_sysfs(self):
        d = b.DeviceInfo(
            object_path="/battery/BAT0",
            charge_start_threshold=40,
            charge_end_threshold=80,
            sysfs_start_threshold=20,
            sysfs_end_threshold=75,
        )
        self.assertEqual(d.effective_thresholds(), (20, 75))

    def test_effective_thresholds_upower_only(self):
        d = b.DeviceInfo(
            object_path="/battery/BAT0",
            charge_start_threshold=40,
            charge_end_threshold=80,
        )
        self.assertEqual(d.effective_thresholds(), (40, 80))

    def test_effective_thresholds_zero_zero_is_unknown(self):
        d = b.DeviceInfo(
            object_path="/battery/BAT0",
            charge_start_threshold=0,
            charge_end_threshold=0,
        )
        self.assertEqual(d.effective_thresholds(), (None, None))

    def test_technology_code_contract(self):
        self.assertTrue(hasattr(b, "TECH_CODES"))
        self.assertTrue(hasattr(b.DeviceInfo, "technology_code"))
        codes = set(b.TECH_CODES.values())
        for tech_id in sorted(b.TECH_CODES.keys()):
            d = b.DeviceInfo(object_path="/battery/BAT0", technology=tech_id)
            self.assertIn(d.technology_code, codes, f"technology={tech_id} -> {d.technology_code!r} not in TECH_CODES")
        d = b.DeviceInfo(object_path="/battery/BAT0", technology=999)
        self.assertIn(d.technology_code, codes)


class TestSysfsPowerRate(unittest.TestCase):
    def _make_battery_sysfs(self, root: Path) -> Path:
        battery = root / "BAT0"
        battery.mkdir()
        for name, value in {
            "type": "Battery",
            "current_now": "1500000",
            "voltage_now": "12000000",
            "status": "Discharging",
            "energy_now": "36000000",
            "energy_full": "48000000",
            "energy_full_design": "50000000",
        }.items():
            (battery / name).write_text(value, encoding="utf-8")
        return battery

    def test_sysfs_power_now_overrides_smoothed_upower_rate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            battery = self._make_battery_sysfs(root)
            (battery / "power_now").write_text("18000000", encoding="utf-8")
            dev = b.DeviceInfo(
                object_path="/battery/BAT0",
                native_path="BAT0",
                state=b.STATE_DISCHARGING,
                energy=36.0,
                energy_full=48.0,
                energy_rate=9.7,
            )
            client = b.UPowerClient.__new__(b.UPowerClient)
            with patch.object(b, "SYSFS_PS", str(root)):
                client._enrich_from_sysfs(dev)

        self.assertAlmostEqual(dev.energy_rate, 18.0)
        self.assertEqual(dev.energy_rate_source, "sysfs_power_now")
        self.assertEqual(dev.time_to_empty, 7200)

    def test_sysfs_current_voltage_is_used_when_power_now_is_missing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._make_battery_sysfs(root)
            dev = b.DeviceInfo(
                object_path="/battery/BAT0",
                native_path="BAT0",
                state=b.STATE_DISCHARGING,
                energy=36.0,
                energy_full=48.0,
                energy_rate=9.7,
            )
            client = b.UPowerClient.__new__(b.UPowerClient)
            with patch.object(b, "SYSFS_PS", str(root)):
                client._enrich_from_sysfs(dev)

        self.assertAlmostEqual(dev.energy_rate, 18.0)
        self.assertEqual(dev.energy_rate_source, "sysfs_current_voltage")

    def test_design_voltage_is_not_used_as_a_live_power_measurement(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            battery = self._make_battery_sysfs(root)
            (battery / "voltage_now").unlink()
            (battery / "voltage_min_design").write_text("11000000", encoding="utf-8")
            client = b.UPowerClient.__new__(b.UPowerClient)
            with patch.object(b, "SYSFS_PS", str(root)):
                dev = client._read_sysfs_device("BAT0")

        self.assertIsNotNone(dev)
        self.assertEqual(dev.energy_rate, 0.0)
        self.assertEqual(dev.energy_rate_source, "unavailable")


if __name__ == "__main__":
    unittest.main()
