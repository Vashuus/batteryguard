"""Sampling of top "energy-consuming" processes as a CPU-based estimate.

There is no per-process energy source in user Linux; it is estimated:
  W_process = (cpu_process / cpu_total) * W_system_on_battery

In the Flatpak sandbox the host /proc is not visible: it is detected and
reported as unavailable (no kill buttons).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger(__name__)

try:
    import psutil  # type: ignore
except Exception:  # pragma: no cover
    psutil = None  # type: ignore


@dataclass
class ProcessSample:
    pid: int
    name: str
    cpu_percent: float
    estimated_watts: Optional[float]
    cmdline: str = ""


def is_flatpak() -> bool:
    return bool(os.environ.get("FLATPAK_ID")) or os.path.exists("/.flatpak-info")


def process_monitoring_available() -> tuple[bool, str, str]:
    """Devuelve (disponible, motivo_si_no, reason_code)."""
    if psutil is None:
        return False, "psutil is not installed.", "no_psutil"
    # In Flatpak sandbox, /proc is the sandbox's proc; process list is not the host's.
    if is_flatpak():
        return False, "Not available inside the Flatpak sandbox.", "flatpak"
    # Heuristic: if we can see very few pids and cannot access most, treat as restricted.
    try:
        pids = psutil.pids()
    except Exception as e:
        return False, f"Could not read the process list: {e}", "other"
    if len(pids) < 5:
        return False, "Process list is not available in this environment.", "no_pids"
    # Check accessibility of a few pids
    accessible = 0
    for pid in pids[:20]:
        try:
            p = psutil.Process(pid)
            _ = p.name()
            accessible += 1
        except Exception:
            continue
    if accessible == 0:
        return False, "No permission to read system processes.", "no_permission"
    return True, "", "ok"


class ProcessMonitor:
    def __init__(self) -> None:
        self._primed = False
        self._available, self._reason, self._reason_code = process_monitoring_available()

    @property
    def available(self) -> bool:
        return self._available

    @property
    def reason(self) -> str:
        return self._reason

    @property
    def reason_code(self) -> str:
        return self._reason_code

    def refresh_availability(self) -> None:
        self._available, self._reason, self._reason_code = process_monitoring_available()

    def prime(self) -> None:
        """Primera llamada para inicializar cpu_percent de psutil."""
        if not self.available or psutil is None:
            return
        try:
            psutil.cpu_percent(interval=None)
            for p in psutil.process_iter(attrs=["pid"]):
                try:
                    p.cpu_percent(interval=None)
                except Exception:
                    continue
            self._primed = True
        except Exception as e:
            log.debug("Could not import psutil: %s", e)

    def sample(self, system_discharge_watts: Optional[float], limit: int = 8) -> list[ProcessSample]:
        if not self.available or psutil is None:
            return []
        if not self._primed:
            self.prime()
            # First sample is not meaningful; return empty and let next tick fill.
            return []

        total_cpu = 0.0
        try:
            total_cpu = float(psutil.cpu_percent(interval=None) or 0.0)
        except Exception:
            total_cpu = 0.0
        # cpu_percent can be >100 on multi-core; normalize by cpu_count
        cpu_count = psutil.cpu_count(logical=True) or 1
        total_cpu_norm = max(total_cpu, 0.0)  # already percent of total on psutil
        # Some psutil versions return sum across cores; detect and normalize
        # If > 100 * 0.95, assume it's per-core sum.
        if total_cpu_norm > 100.0 * 1.05:
            total_cpu_norm = total_cpu_norm / cpu_count

        samples: list[ProcessSample] = []
        for proc in psutil.process_iter(attrs=["pid", "name", "cmdline"]):
            try:
                cpu = float(proc.cpu_percent(interval=None) or 0.0)
            except Exception:
                continue
            if cpu <= 0.0:
                continue
            # Normalize per-proc the same way
            cpu_norm = cpu
            if cpu_norm > 100.0 * 1.05:
                cpu_norm = cpu_norm / cpu_count
            est_w: Optional[float] = None
            if system_discharge_watts and system_discharge_watts > 0 and total_cpu_norm > 0.5:
                share = min(max(cpu_norm / total_cpu_norm, 0.0), 1.0)
                est_w = share * system_discharge_watts
            elif system_discharge_watts and system_discharge_watts > 0 and total_cpu_norm <= 0.5:
                # low total cpu reading: avoid wild numbers, show N/A-ish by leaving None
                est_w = None
            name = ""
            cmdline = ""
            try:
                info = proc.info
                name = str(info.get("name") or "") or f"PID {proc.pid}"
                cmd = info.get("cmdline") or []
                if isinstance(cmd, list):
                    cmdline = " ".join(cmd)
            except Exception:
                name = name or f"PID {proc.pid}"
            samples.append(ProcessSample(
                pid=int(proc.pid),
                name=name,
                cpu_percent=cpu_norm,
                estimated_watts=est_w,
                cmdline=cmdline,
            ))

        samples.sort(key=lambda s: (s.estimated_watts or 0.0, s.cpu_percent), reverse=True)
        return samples[:limit]

    def terminate(self, pid: int) -> tuple[bool, str]:
        if not self.available or psutil is None:
            return False, "Process monitoring is not available."
        try:
            p = psutil.Process(pid)
            p.terminate()
            return True, f"Termination signal sent to PID {pid}."
        except psutil.NoSuchProcess:
            return False, "Process no longer exists."
        except psutil.AccessDenied:
            return False, "Permission denied to terminate the process."
        except Exception as e:
            return False, f"Could not terminate: {e}"

    def kill(self, pid: int) -> tuple[bool, str]:
        if not self.available or psutil is None:
            return False, "Process monitoring is not available."
        try:
            p = psutil.Process(pid)
            p.kill()
            return True, f"Force kill sent to PID {pid}."
        except psutil.NoSuchProcess:
            return False, "Process no longer exists."
        except psutil.AccessDenied:
            return False, "Permission denied to force kill."
        except Exception as e:
            return False, f"Could not force kill: {e}"
