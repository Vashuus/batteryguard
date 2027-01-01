import os
import unittest
from unittest.mock import MagicMock, patch

from guardia_energia.core import processes as proc


class TestProcesses(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        os.environ.pop("FLATPAK_ID", None)

    def tearDown(self):
        self.env_patch.stop()

    def test_is_flatpak_env(self):
        with patch.object(proc.os.path, "exists", return_value=False):
            self.assertFalse(proc.is_flatpak())
            os.environ["FLATPAK_ID"] = "io.github.vashuus.GuardiaEnergia"
            self.assertTrue(proc.is_flatpak())
            os.environ.pop("FLATPAK_ID")

    def test_is_flatpak_info_file(self):
        with patch.object(proc.os.path, "exists", return_value=True):
            self.assertTrue(proc.is_flatpak())

    def test_monitoring_available_normal(self):
        mock_psutil = MagicMock()
        mock_psutil.pids.return_value = list(range(1, 30))
        mock_psutil.Process.return_value.name.return_value = "bash"
        with patch.object(proc, "psutil", mock_psutil), \
             patch.object(proc, "is_flatpak", return_value=False):
            result = proc.process_monitoring_available()
        self.assertGreaterEqual(len(result), 2)
        ok, reason = result[0], result[1]
        self.assertTrue(ok)
        self.assertEqual(reason, "")
        if len(result) >= 3:
            self.assertEqual(result[2], "ok")

    def test_monitoring_unavailable_no_psutil(self):
        with patch.object(proc, "psutil", None):
            result = proc.process_monitoring_available()
        self.assertFalse(result[0])
        self.assertTrue(result[1])
        if len(result) >= 3:
            self.assertEqual(result[2], "no_psutil")

    def test_monitoring_unavailable_flatpak(self):
        mock_psutil = MagicMock()
        with patch.object(proc, "psutil", mock_psutil), \
             patch.object(proc, "is_flatpak", return_value=True):
            result = proc.process_monitoring_available()
        self.assertFalse(result[0])
        self.assertTrue(result[1])
        if len(result) >= 3:
            self.assertEqual(result[2], "flatpak")

    def test_monitoring_unavailable_restricted_pids(self):
        mock_psutil = MagicMock()
        mock_psutil.pids.return_value = [1, 2]
        with patch.object(proc, "psutil", mock_psutil), \
             patch.object(proc, "is_flatpak", return_value=False):
            result = proc.process_monitoring_available()
        self.assertFalse(result[0])
        self.assertTrue(result[1])
        if len(result) >= 3:
            self.assertEqual(result[2], "no_pids")

    def test_monitoring_unavailable_permission_denied(self):
        mock_psutil = MagicMock()
        mock_psutil.pids.return_value = list(range(1, 30))
        mock_psutil.Process.side_effect = PermissionError("denied")
        with patch.object(proc, "psutil", mock_psutil), \
             patch.object(proc, "is_flatpak", return_value=False):
            result = proc.process_monitoring_available()
        self.assertFalse(result[0])
        self.assertTrue(result[1])
        if len(result) >= 3:
            self.assertEqual(result[2], "no_permission")

    def test_process_monitor_reason_code(self):
        self.assertTrue(hasattr(proc.ProcessMonitor, "reason_code"))
        mock_psutil = MagicMock()
        mock_psutil.pids.return_value = list(range(1, 30))
        mock_psutil.Process.return_value.name.return_value = "bash"
        with patch.object(proc, "psutil", mock_psutil), \
             patch.object(proc, "is_flatpak", return_value=False):
            mon = proc.ProcessMonitor()
            self.assertTrue(mon.available)
            self.assertIsInstance(mon.reason_code, str)
            self.assertTrue(mon.reason_code)

        with patch.object(proc, "psutil", None):
            mon = proc.ProcessMonitor()
            self.assertFalse(mon.available)
            self.assertEqual(mon.reason_code, "no_psutil")

    def test_estimated_watts_normalize_process_cpu_across_logical_cpus(self):
        watts = proc.estimate_process_watts(
            process_cpu_percent=100.0,
            total_cpu_percent=50.0,
            logical_cpu_count=8,
            system_watts=20.0,
        )
        self.assertAlmostEqual(watts or 0.0, 5.0)

    def test_process_sample_uses_same_cpu_scale_as_system(self):
        processes = []
        for pid in (101, 102):
            process = MagicMock()
            process.pid = pid
            process.cpu_percent.return_value = 100.0
            process.info = {
                "name": f"worker-{pid}",
                "cmdline": [],
                "create_time": float(pid),
            }
            processes.append(process)

        mock_psutil = MagicMock()
        mock_psutil.cpu_percent.return_value = 50.0
        mock_psutil.cpu_count.return_value = 8
        mock_psutil.process_iter.return_value = processes
        with patch.object(proc, "psutil", mock_psutil), \
             patch.object(proc, "process_monitoring_available", return_value=(True, "", "ok")):
            monitor = proc.ProcessMonitor()
            monitor._primed = True
            samples = monitor.sample(20.0, limit=None, include_idle=True)

        self.assertEqual(len(samples), 2)
        self.assertAlmostEqual(samples[0].estimated_watts or 0.0, 5.0)
        self.assertAlmostEqual(samples[1].estimated_watts or 0.0, 5.0)
        self.assertNotEqual(samples[0].identity, samples[1].identity)
