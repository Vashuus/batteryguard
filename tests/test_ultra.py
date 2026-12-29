import os
import subprocess
import unittest
from unittest.mock import patch

from guardia_energia.core import ultra as u

STATE_FILE = "/var/lib/guardia-energia/rescate.state"


def _completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _call_base_cmd(action):
    """Build a command for an explicit root-only action."""
    return u._helper_base_cmd(action)


def _status_cmd():
    if hasattr(u, "_helper_cmd"):
        return u._helper_cmd(False)
    return u._helper_base_cmd()


class TestUltra(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        os.environ.pop("FLATPAK_ID", None)

    def tearDown(self):
        self.env_patch.stop()

    def test_status_parses_active_inactive(self):
        with patch.object(u, "_run", return_value=_completed("active\n")) as run:
            st = u.get_status()
        self.assertTrue(st.available)
        self.assertTrue(st.active)
        self.assertEqual(run.call_args[0][0][-1], "status")

        with patch.object(u, "_run", return_value=_completed("inactive\n")):
            st = u.get_status()
        self.assertTrue(st.active is False)

    def test_status_state_file_fallback(self):
        # When helper execution fails, read the legacy state marker.
        import io

        with patch.object(u, "_run", side_effect=OSError("helper failed")), \
             patch.object(u, "open", return_value=io.StringIO("ACTIVE=1\n"), create=True):
            st = u.get_status()
        self.assertEqual(u.STATE_FILE, STATE_FILE)
        self.assertTrue(st.active)
        self.assertEqual(st.error_code, "ok")

    def test_error_code_values(self):
        with patch.object(u, "_run", side_effect=FileNotFoundError("missing")), \
             patch.object(u, "_read_state_file", return_value=None):
            st = u.get_status()
        self.assertFalse(st.available)
        self.assertTrue(hasattr(st, "error_code"), "UltraStatus must expose error_code")
        self.assertIsInstance(st.error_code, str)
        self.assertTrue(st.error_code)

    def test_unrecognized_helper_status_is_not_reported_as_inactive(self):
        with patch.object(u, "_run", return_value=_completed("unexpected output\n")), \
             patch.object(u, "_read_state_file", return_value=None):
            st = u.get_status()
        self.assertFalse(st.available)
        self.assertEqual(st.error_code, "other")

    def test_set_active_uses_explicit_commands_and_verifies_state(self):
        with patch.object(u, "_run", side_effect=[
            _completed("active\n"),
            _completed("active\n"),
            _completed("inactive\n"),
            _completed("inactive\n"),
        ]) as run:
            active = u.set_active(True)
            inactive = u.set_active(False)
        self.assertTrue(active.active)
        self.assertEqual(active.error_code, "ok")
        self.assertFalse(inactive.active)
        self.assertEqual(inactive.error_code, "ok")
        self.assertEqual(run.call_args_list[0][0][0][-1], "on")
        self.assertEqual(run.call_args_list[2][0][0][-1], "off")

    def test_set_active_reports_partial_application(self):
        with patch.object(u, "_run", side_effect=[
            _completed("active\n", "brightness write failed", returncode=1),
            _completed("active\n"),
        ]):
            status = u.set_active(True)
        self.assertTrue(status.active)
        self.assertEqual(status.error_code, "other")
        self.assertIn("brightness write failed", status.message)

    def test_set_active_reports_sudoers_denial(self):
        with patch.object(u, "_run", side_effect=[
            _completed("", "user is not allowed to execute this command", returncode=1),
            _completed("inactive\n"),
        ]):
            status = u.set_active(True)
        self.assertTrue(status.available)
        self.assertFalse(status.active)
        self.assertEqual(status.error_code, "not_authorized")

    def test_helper_base_cmd_sudo_policy(self):
        with patch.object(u.os.path, "exists", return_value=True), \
             patch.object(u.shutil, "which", return_value="/usr/bin/sudo"), \
             patch.object(u.os, "geteuid", return_value=1000, create=True):
            status_cmd = _status_cmd()
            action_cmd = _call_base_cmd("on")
        self.assertNotIn("sudo", status_cmd, "status must not require sudo")
        self.assertIn("sudo", action_cmd, "state changes must use sudo")
        self.assertEqual(action_cmd[-1], "on")


if __name__ == "__main__":
    unittest.main()
