"""Ultra Rescue mode toggle.

The real power tweaks require root. We try to use the installed system helper.
This module is best-effort and reports clear status/errors.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import List, Optional

HELPER_PATH = "/usr/local/sbin/ultra-ahorro"
HELPER_CMD = "ultra-ahorro"
STATE_FILE = "/var/lib/guardia-energia/rescate.state"


@dataclass
class UltraStatus:
    available: bool
    active: bool
    message: str = ""
    detail: str = ""
    error_code: str = ""


def _is_flatpak() -> bool:
    return bool(os.environ.get("FLATPAK_ID")) or os.path.exists("/.flatpak-info")


def _flatpak_spawn() -> Optional[str]:
    return shutil.which("flatpak-spawn")


def _helper_exists() -> bool:
    if os.path.exists(HELPER_PATH):
        return True
    return shutil.which(HELPER_CMD) is not None


def _run(cmd: List[str], timeout: int = 25) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _helper_cmd(with_sudo: bool) -> List[str]:
    # In Flatpak we must go through the host. Only actions need sudo -n;
    # status just reads a world-readable state file.
    if _is_flatpak():
        fs = _flatpak_spawn()
        if fs and os.path.exists("/.flatpak-info"):
            if with_sudo:
                return [fs, "--host", "sudo", "-n", HELPER_PATH]
            return [fs, "--host", HELPER_PATH]
        base = [HELPER_PATH]
    else:
        if os.path.exists(HELPER_PATH):
            base = [HELPER_PATH]
        else:
            found = shutil.which(HELPER_CMD)
            base = [found or HELPER_CMD]
    if with_sudo and hasattr(os, "geteuid") and os.geteuid() != 0:
        sudo = shutil.which("sudo")
        if sudo:
            return [sudo, "-n"] + base
    return base


def _helper_base_cmd() -> List[str]:
    """Comando para acciones que requieren root (toggle)."""
    return _helper_cmd(True)


def _read_state_file() -> Optional[bool]:
    """Lee el archivo de estado del helper; None si no es accesible."""
    try:
        with open(STATE_FILE, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return None
    for line in txt.splitlines():
        if line.strip() == "ACTIVE=1":
            return True
    return False


def _parse_status_output(out: str) -> Optional[bool]:
    """Interpreta `active`/`inactive` del helper y formatos legacy tolerados."""
    for line in out.splitlines():
        line_s = line.strip().lower()
        if line_s == "active":
            return True
        if line_s == "inactive":
            return False
    out_l = out.lower()
    if ("ultra ahorro activo: sí" in out_l) or ("ultra ahorro activo: si" in out_l) or ("active: yes" in out_l) or ("rescue active: yes" in out_l):
        return True
    for line in out.splitlines():
        line_s = line.strip().lower()
        if line_s.startswith("ultra ahorro activo:") or line_s.startswith("rescue active:"):
            return ("sí" in line_s) or ("si" in line_s) or ("yes" in line_s) or ("true" in line_s)
    return None


def get_status() -> UltraStatus:
    cmd = _helper_cmd(False) + ["status"]
    try:
        cp = _run(cmd, timeout=10)
    except FileNotFoundError:
        active = _read_state_file()
        if active is not None:
            return UltraStatus(True, active, "Status read from state file.", error_code="ok")
        return UltraStatus(False, False, "Rescue helper is not installed.", error_code="not_installed")
    except Exception as e:
        active = _read_state_file()
        if active is not None:
            return UltraStatus(True, active, "Status read from state file.", error_code="ok")
        return UltraStatus(_helper_exists(), False, f"Could not query Rescue status: {e}", error_code="other")

    out = ((cp.stdout or "") + "\n" + (cp.stderr or "")).strip()
    out_l = out.lower()
    parsed = _parse_status_output(out)

    if cp.returncode == 0:
        if parsed is None:
            active = bool(_read_state_file())
            return UltraStatus(True, active, out or "Could not read Rescue status.", error_code="other")
        return UltraStatus(True, parsed, out, error_code="ok")

    active = parsed if parsed is not None else bool(_read_state_file())
    if cp.returncode == 127 or "no such file" in out_l or "not found" in out_l:
        return UltraStatus(False, active, "Rescue helper is not installed on the host.", out, error_code="not_installed")
    if "not authorized" in out_l or "a password is required" in out_l or "permission" in out_l or "polkit" in out_l or "sudo:" in out_l:
        return UltraStatus(True, active, out or "Not authorized to read Rescue status.", error_code="not_authorized")
    return UltraStatus(True, active, out or "Could not read Rescue status.", error_code="other")


def toggle() -> UltraStatus:
    base = _helper_base_cmd()
    cmd = base + ["toggle"]
    try:
        cp = _run(cmd, timeout=25)
    except FileNotFoundError:
        # try pkexec on host as last resort (non-flatpak)
        if not _is_flatpak() and shutil.which("pkexec"):
            try:
                cp = _run(["pkexec", HELPER_PATH, "toggle"], timeout=60)
            except Exception as e:
                return UltraStatus(False, False, "Rescue helper is not installed.", str(e), error_code="not_installed")
        else:
            return UltraStatus(False, False, "Rescue helper is not installed.", error_code="not_installed")
    except Exception as e:
        return UltraStatus(False, False, "Could not run Rescue helper.", str(e), error_code="other")

    out = ((cp.stdout or "") + "\n" + (cp.stderr or "")).strip()
    out_l = out.lower()

    # Always trust actual status after toggle attempt (handles "already active" and races)
    st = get_status()
    st.detail = out
    if cp.returncode == 0:
        st.available = True
        st.error_code = "ok"
        if not st.message:
            st.message = out
        return st

    if cp.returncode == 127 or "no such file" in out_l or "not found" in out_l:
        return UltraStatus(False, st.active, "Rescue helper is not installed on the host.", out, error_code="not_installed")
    # Permission denied / polkit canceled / sudo password required
    if cp.returncode == 126 or "not authorized" in out_l or "a password is required" in out_l or "permission" in out_l or "polkit" in out_l or "sudo:" in out_l:
        st.available = True
        st.message = "Not authorized to change Rescue mode (needs root). " + (out.splitlines()[-1] if out else "")
        st.error_code = "not_authorized"
        return st
    st.available = True if st.available else _helper_exists()
    st.error_code = "other"
    if not st.message:
        st.message = out or "Could not change Rescue mode."
    return st
