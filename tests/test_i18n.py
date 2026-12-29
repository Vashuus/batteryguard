import os
import unittest

from guardia_energia.i18n import (
    CATALOGS,
    LANG_EN,
    LANG_ES,
    LANG_ZH,
    SUPPORTED,
    detect_language,
    get_language,
    profile_label,
    set_language,
    status_label,
    t,
)


class TestI18n(unittest.TestCase):
    def tearDown(self):
        # reset to detected/default-ish English to avoid leaking state
        set_language(LANG_EN)
        os.environ.pop("GUARDIA_LANG", None)
        os.environ.pop("ENERGY_GUARDIAN_LANG", None)

    def test_supported_catalogs_present(self):
        self.assertEqual(tuple(SUPPORTED), (LANG_EN, LANG_ES, LANG_ZH))
        for code in SUPPORTED:
            self.assertIn(code, CATALOGS)
            self.assertIsInstance(CATALOGS[code], dict)
            self.assertGreater(len(CATALOGS[code]), 10)

    def test_detect_language_env_override(self):
        os.environ["GUARDIA_LANG"] = "es_MX"
        self.assertEqual(detect_language(), LANG_ES)
        os.environ["GUARDIA_LANG"] = "zh-CN"
        self.assertEqual(detect_language(), LANG_ZH)
        os.environ["GUARDIA_LANG"] = "en_US"
        self.assertEqual(detect_language(), LANG_EN)

    def test_detect_language_energy_guardian_env_override(self):
        os.environ.pop("GUARDIA_LANG", None)
        os.environ["ENERGY_GUARDIAN_LANG"] = "es"
        self.assertEqual(detect_language(), LANG_ES)

    def test_set_get_language(self):
        set_language(LANG_ES)
        self.assertEqual(get_language(), LANG_ES)
        set_language(LANG_ZH)
        self.assertEqual(get_language(), LANG_ZH)
        # unsupported language should not change current
        set_language("xx")
        self.assertEqual(get_language(), LANG_ZH)

    def test_t_formatting_and_fallback(self):
        set_language(LANG_EN)
        self.assertEqual(t("time.m", m=5), "5 min")
        # unknown key falls back to key itself
        self.assertEqual(t("no.such.key.exists"), "no.such.key.exists")
        # formatting failure should return unformatted text rather than raise
        msg = t("time.m")  # missing placeholder
        self.assertIsInstance(msg, str)

    def test_status_and_profile_labels(self):
        set_language(LANG_EN)
        self.assertEqual(status_label("charging"), t("status.charging"))
        self.assertEqual(status_label("unknown-code"), t("status.unknown"))
        self.assertEqual(profile_label("balanced"), t("profile.balanced"))
        self.assertIsInstance(profile_label("nope"), str)
        self.assertTrue(profile_label("nope"))

    def test_catalog_parity_keys_and_placeholders(self):
        en = CATALOGS[LANG_EN]
        es = CATALOGS[LANG_ES]
        zh = CATALOGS[LANG_ZH]
        self.assertEqual(set(en.keys()), set(es.keys()), "es catalog keys must match en")
        self.assertEqual(set(en.keys()), set(zh.keys()), "zh catalog keys must match en")

        # placeholder parity: same {name} fields for each key
        import string
        formatter = string.Formatter()

        def fields(text):
            names = []
            for _, name, _, _ in formatter.parse(text):
                if name is None:
                    continue
                # ignore format specs like {m:02d}
                names.append(name)
            return sorted(names)

        for key in en.keys():
            en_fields = fields(en[key])
            self.assertEqual(en_fields, fields(es[key]), f"placeholder mismatch for {key} (es)")
            self.assertEqual(en_fields, fields(zh[key]), f"placeholder mismatch for {key} (zh)")

    def test_catalog_values_are_non_empty_strings(self):
        for code, catalog in CATALOGS.items():
            for key, value in catalog.items():
                self.assertIsInstance(key, str)
                self.assertIsInstance(value, str, f"{code}:{key} not a string")
                self.assertTrue(value.strip(), f"{code}:{key} is empty")


if __name__ == "__main__":
    unittest.main()
