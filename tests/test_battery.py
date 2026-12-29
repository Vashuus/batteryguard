import unittest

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


if __name__ == "__main__":
    unittest.main()
