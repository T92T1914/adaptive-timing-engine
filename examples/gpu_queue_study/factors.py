"""The factors of the pass time study, each one change from a plain back to back pass.

The caller gives the way to launch a chunk, record an event and read the generation,
so this file imports nothing from the card and its order of work can be tested without
one. The protocol is in docs/gpu-pass-factors.md.
"""
import random
import sys
import sysconfig
import threading
import time

from depth import run_depth

# graph is a floor and only an instrument. A graph cannot stop between chunks.
CONDITIONS = ("base", "record", "query", "read", "thread", "graph")
# Each arrival of the thread condition comes from this Poisson load, counted against
# the mean pass with every chunk queued, as in the depth predictions.
ARRIVAL_LOAD = 1.5


def run_pass(condition, chunk_list, value, run_chunk, new_event=None, read=None):
    """Launch every chunk of one pass as the condition says. The graph is replayed elsewhere.

    base and thread launch the chunks and nothing else. record makes an event after every
    launch. query does what the depth pass does with every chunk queued, an event query
    before a launch and an event after it. read calls `read` before every launch after the
    first, and the caller keeps the generation from ever going stale.
    """
    if condition in ("base", "thread"):
        for chunk in chunk_list:
            value = run_chunk(chunk, value)
    elif condition == "record":
        events = []
        for chunk in chunk_list:
            value = run_chunk(chunk, value)
            events.append(new_event())
    elif condition == "query":
        value, _, _ = run_depth(chunk_list, value, None, run_chunk, new_event)
    elif condition == "read":
        for position, chunk in enumerate(chunk_list):
            if position:
                read()
            value = run_chunk(chunk, value)
    else:
        raise ValueError(f"no pass for condition {condition!r}")
    return value


class ArrivalThread:
    """A second Python thread that does what the arrival loop does and wakes no worker.

    It sleeps to a Poisson schedule, notes the time and notifies a condition that nobody
    waits on. It never spins.
    """

    def __init__(self, unit_seconds, load=ARRIVAL_LOAD, seed=7):
        self.spacing = unit_seconds / load
        self.rng = random.Random(f"factor/{load}/{seed}")
        self.arrived = []
        self._condition = threading.Condition()
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        target = time.perf_counter()
        while not self._stop:
            target += self.rng.expovariate(1.0) * self.spacing
            remaining = target - time.perf_counter()
            if remaining > 0:
                time.sleep(remaining)
            self.arrive()

    def arrive(self):
        with self._condition:
            self.arrived.append(time.perf_counter())
            self._condition.notify_all()

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *error):
        self._stop = True
        self._thread.join(timeout=30)


def hags_setting(value):
    """The HwSchMode registry value in words. No value means nothing was set."""
    return {2: "on", 1: "off"}.get(value, "not set")


def read_hags():
    """Read the configured hardware accelerated GPU scheduling setting. Changes nothing."""
    if sys.platform != "win32":
        return None
    import winreg
    key_path = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
            return winreg.QueryValueEx(key, "HwSchMode")[0]
    except FileNotFoundError:
        return None


def high_resolution_timer():
    """Whether Windows gives a high resolution waitable timer, which time.sleep asks for."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateWaitableTimerExW.restype = wintypes.HANDLE
    kernel32.CreateWaitableTimerExW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR, wintypes.DWORD,
                                                wintypes.DWORD)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.CreateWaitableTimerExW(None, None, 0x00000002, 0x001F0003)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def host_receipt():
    """The Python build, the sleep timer and the scheduling setting, all only read."""
    gil_enabled = getattr(sys, "_is_gil_enabled", lambda: True)()
    return {
        "python": sys.version,
        "free_threaded_build": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
        "gil_enabled": gil_enabled,
        "switch_interval_seconds": sys.getswitchinterval(),
        "high_resolution_waitable_timer": high_resolution_timer(),
        "hardware_accelerated_gpu_scheduling": hags_setting(read_hags()),
        "hardware_accelerated_gpu_scheduling_source": "HwSchMode registry value, read only",
    }
