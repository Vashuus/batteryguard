import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class TestAppRun(unittest.TestCase):
    def run_apprun(self, bundle_version, host_version):
        with tempfile.TemporaryDirectory() as temp_dir:
            app_dir = Path(temp_dir) / "image"
            app_dir.mkdir()
            app_run = app_dir / "AppRun"
            app_run.write_text((ROOT / "packaging" / "AppRun").read_text())
            app_run.chmod(0o755)

            if bundle_version is not None:
                site_packages = (
                    app_dir / "usr" / "lib" / f"python{bundle_version}" / "site-packages"
                )
                (site_packages / "guardia_energia").mkdir(parents=True)

            fake_python = Path(temp_dir) / "python"
            fake_python.write_text(
                """#!/usr/bin/env bash
set -eu
if [[ "$1" == "-c" ]]; then
    case "$2" in
        *sys.version_info*) printf '%s\\n' "$TEST_HOST_VERSION" ;;
        *sysconfig.get_paths*) printf '%s\\n' "$TEST_HOST_SITE" ;;
        *) exit 90 ;;
    esac
elif [[ "$1" == "-m" && "$2" == "guardia_energia" ]]; then
    case ":$PYTHONPATH:" in
        *":$TEST_EXPECTED_SITE:"*) exit 0 ;;
        *) exit 91 ;;
    esac
else
    exit 92
fi
"""
            )
            fake_python.chmod(0o755)
            host_site = str(Path(temp_dir) / "host-site")
            expected_site = (
                str(app_dir / "usr" / "lib" / f"python{bundle_version}" / "site-packages")
                if bundle_version is not None
                else str(app_dir / "usr" / "lib" / f"python{host_version}" / "site-packages")
            )
            env = os.environ | {
                "PYTHON": str(fake_python),
                "TEST_HOST_VERSION": host_version,
                "TEST_HOST_SITE": host_site,
                "TEST_EXPECTED_SITE": expected_site,
            }
            return subprocess.run(
                [str(app_run)],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )

    def test_uses_matching_host_python_bundle(self):
        result = self.run_apprun("3.15", "3.15")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_falls_back_when_host_python_minor_differs(self):
        result = self.run_apprun("3.14", "3.15")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_reports_missing_bundled_package(self):
        result = self.run_apprun(None, "3.15")
        self.assertEqual(result.returncode, 1)
        self.assertIn("bundled Python package missing", result.stderr)


if __name__ == "__main__":
    unittest.main()
