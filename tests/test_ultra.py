import inspect
import os
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from guardia_energia.core import ultra as u

STATE_FILE = "/var/lib/guardia-energia/rescate.state"


def _completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _call_base_cmd(action):
    """Call _helper_base_cmd (toggle/root command) tolerant to signature changes."""
    try:
        sig = inspect.signature(u._helper_base_cmd)
        params = list(sig.parameters.values())
    except (TypeError, ValueError):
        params = []
    if params:
        return u._helper_base_cmd(action)
    return u._helper_base_cmd()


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
        # When helper execution fails, fallback to /var/lib/guardia-energia/rescue.state
        import io

        with patch.object(u, "_run", side_effect=OSError("helper failed")), \
             patch.object(u, "open", return_value=io.StringIO("ACTIVE=1\n"), create=True):
            st = u.get_status()
        self.assertIn(u.STATE_FILE, ("/var/lib/guardia-energia/rescate.state", STATE_FILE))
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

    def test_toggle_parses_active_inactive_and_error_code(self):
        with patch.object(u, "_run", side_effect=[
                 _completed("active\n"),
                 _completed("active\n"),
                 _completed("inactive\n"),
                 _completed("inactive\n"),
                 _completed("", "permission denied", returncode=1),
                 _completed("inactive\n"),
             ]):
            st1 = u.toggle()
            self.assertTrue(st1.active)
            st2 = u.toggle()
            self.assertFalse(st2.active)
            st3 = u.toggle()
            self.assertTrue(hasattr(st3, "error_code"))
            self.assertIsInstance(st3.error_code, str)

    def test_helper_base_cmd_sudo_policy(self):
        with patch.object(u.os.path, "exists", return_value=True), \
             patch.object(u.shutil, "which", return_value="/usr/bin/sudo"), \
             patch.object(u.os, "geteuid", return_value=1000, create=True):
            status_cmd = _status_cmd()
            toggle_cmd = _call_base_cmd("toggle")
        self.assertNotIn("sudo", status_cmd, "status must not require sudo")
        self.assertIn("sudo", toggle_cmd, "toggle must use sudo")


if __name__ == "__main__":
    unittest.main()
