import unittest
from unittest.mock import MagicMock, patch

from gi.repository import GLib

from guardia_energia.core import power as p


class TestPowerConstants(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(
            list(p.PROFILES),
            [p.PROFILE_PERFORMANCE, p.PROFILE_BALANCED, p.PROFILE_SAVER],
        )
        self.assertEqual(
            [p.PROFILE_PERFORMANCE, p.PROFILE_BALANCED, p.PROFILE_SAVER],
            ["performance", "balanced", "power-saver"],
        )

    def test_state_active_profile_and_compat_active(self):
        st = p.PowerProfilesState(
            available=True, active_profile="balanced", profiles=list(p.PROFILES)
        )
        self.assertEqual(st.active_profile, "balanced")
        self.assertTrue(hasattr(st, "active"), "PowerProfilesState must provide compatibility .active")
        self.assertEqual(st.active, "balanced")


class TestPowerProfilesClient(unittest.TestCase):
    def test_get_state_unavailable_when_no_bus(self):
        client = p.PowerProfilesClient()
        with patch.object(client, "_ensure_bus", return_value=None):
            st = client.get_state()
        self.assertFalse(st.available)
        self.assertEqual(st.active_profile, "")
        self.assertEqual(st.profiles, [])

    def test_get_state_unavailable_when_no_props(self):
        client = p.PowerProfilesClient()
        with patch.object(client, "_get_all_props", return_value=(None, {})):
            st = client.get_state()
        self.assertFalse(st.available)
        self.assertEqual(st.active_profile, "")

    def test_get_state_reads_active_profile_from_all_props(self):
        client = p.PowerProfilesClient()
        props = {
            "ActiveProfile": "power-saver",
            "Profiles": [
                {"Profile": GLib.Variant("s", "balanced")},
                {"Profile": GLib.Variant("s", "power-saver")},
                {"Profile": GLib.Variant("s", "performance")},
            ],
            "PerformanceDegraded": "",
        }
        with patch.object(client, "_get_all_props", return_value=("net.hadess.PowerProfiles", props)):
            st = client.get_state()
        self.assertTrue(st.available)
        self.assertEqual(st.active_profile, "power-saver")
        self.assertEqual(st.active, "power-saver")
        self.assertEqual(st.profiles, list(p.PROFILES))
