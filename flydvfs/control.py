"""Run an application and hold an SM clock chosen from the live fraction."""

from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from flydvfs.fraction import compute_fraction, dram_peak_bytes_per_s, window_throughputs
from flydvfs.mapping import LevelHold, position_to_sm_mhz
from flydvfs.nvml import Nvml, NvmlError
from flydvfs.plot import plot_run, write_trace
from flydvfs.validate import SampleValidator
from flydvfs.adaptive import ProbeConfig, ProbeController

TRACE_INTERVAL_S = 0.1
FAILSAFE_S = 3.0

_NATIVE = Path(__file__).resolve().parent / "native"
_SOURCE = _NATIVE / "sampler.cc"
_LIBRARY = _NATIVE / "libflydvfs_sampler.so"


def ensure_sampler() -> Path:
    """Build the CUPTI preload library if the source is newer."""
    if _LIBRARY.exists() and _LIBRARY.stat().st_mtime >= _SOURCE.stat().st_mtime:
        return _LIBRARY
    cuda = os.environ.get("CUDA_HOME", "/usr/local/cuda")
    command = [
        "g++", "-shared", "-fPIC", "-O2", "-std=c++17",
        f"-I{cuda}/include",
        str(_SOURCE), "-o", str(_LIBRARY),
        f"-L{cuda}/lib64", "-lcuda", "-lcupti", "-ldl", "-pthread",
    ]
    # Build into a per-process temp file and rename it into place: the package lives on a shared NFS home, and two hosts
    # starting at once must never load a half-written library (code review #11).
    temp = _LIBRARY.with_name(f".{_LIBRARY.name}.{socket.gethostname()}.{os.getpid()}.tmp")
    command[command.index(str(_LIBRARY))] = str(temp)
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        temp.unlink(missing_ok=True)
        raise RuntimeError(result.stderr.strip() or "failed to build the PM sampler")
    os.replace(temp, _LIBRARY)
    return _LIBRARY


def memory_bus_width_bits(index: int, nvml: "Nvml | None" = None) -> int:
    """Memory bus width of NVML device `index` (code review #10). NVML is asked first, so the index means the same card as
    in every other NVML call. The CUDA fallback numbers devices by CUDA_DEVICE_ORDER, which defaults to FASTEST_FIRST, so it
    is only used when it cannot pick a different card: a single device, or CUDA_DEVICE_ORDER=PCI_BUS_ID."""
    if nvml is not None:
        try:
            return nvml.memory_bus_width_bits(index)
        except NvmlError:
            pass
    import ctypes
    from ctypes import c_int, c_uint, byref, POINTER

    cuda = ctypes.CDLL("libcuda.so.1")
    cuda.cuInit.argtypes = [c_uint]
    cuda.cuInit.restype = c_int
    cuda.cuDeviceGet.argtypes = [POINTER(c_int), c_int]
    cuda.cuDeviceGet.restype = c_int
    cuda.cuDeviceGetAttribute.argtypes = [POINTER(c_int), c_int, c_int]
    cuda.cuDeviceGetAttribute.restype = c_int
    if cuda.cuInit(0) != 0:
        raise NvmlError("cuInit failed while reading the memory bus width")
    count = c_int()
    cuda.cuDeviceGetCount.argtypes = [POINTER(c_int)]
    cuda.cuDeviceGetCount.restype = c_int
    if cuda.cuDeviceGetCount(byref(count)) == 0 and count.value > 1 and os.environ.get("CUDA_DEVICE_ORDER") != "PCI_BUS_ID":
        raise NvmlError("several CUDA devices and CUDA_DEVICE_ORDER is not PCI_BUS_ID: the CUDA index may name another card "
                        "than NVML index %d; set CUDA_DEVICE_ORDER=PCI_BUS_ID" % index)
    device = c_int()
    if cuda.cuDeviceGet(byref(device), index) != 0:
        raise NvmlError(f"CUDA device {index} was not found")
    width = c_int()
    # CU_DEVICE_ATTRIBUTE_GLOBAL_MEMORY_BUS_WIDTH
    if cuda.cuDeviceGetAttribute(byref(width), 37, device) != 0:
        raise NvmlError("failed to read the memory bus width")
    if width.value <= 0:
        raise NvmlError("memory bus width is not positive")
    return width.value


class _Util:
    """Latest NVML GPU utilization, written by the trace thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._percent: float | None = None

    def set(self, percent: float | None) -> None:
        with self._lock:
            self._percent = percent

    def get(self) -> float | None:
        with self._lock:
            return self._percent


class _Samples:
    def __init__(self, fifo: str, validator: SampleValidator, windows_path: Path, util: _Util) -> None:
        self._validator = validator
        self._windows = windows_path.open("w")
        self._util = util
        self.received = 0
        self.valid = 0
        self.reject_reasons: dict[str, int] = {}
        self.restart_reasons: dict[str, int] = {}
        self.max_restart_ms: float | None = None
        self._fd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
        flags = fcntl.fcntl(self._fd, fcntl.F_GETFL)
        fcntl.fcntl(self._fd, fcntl.F_SETFL, flags & ~os.O_NONBLOCK)
        self._latest: dict | None = None
        self._acc_bytes = 0.0
        self._acc_s = 0.0
        self._acc_n = 0
        self._seq = 0
        self._last_valid_at: float | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        pending = b""
        while not self._stop.is_set():
            try:
                chunk = os.read(self._fd, 4096)
            except BlockingIOError:
                time.sleep(0.01)
                continue
            except OSError as exc:
                if not self._stop.is_set():
                    print(f"[flydvfs] sample read failed: {exc}", flush=True)
                break
            if not chunk:
                time.sleep(0.05)
                continue
            pending += chunk
            while b"\n" in pending:
                raw, pending = pending.split(b"\n", 1)
                if not raw.strip():
                    continue
                try:
                    payload = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(payload, dict) and "event" in payload:
                    self._event(payload)
                else:
                    self._window(raw, payload)

    def _event(self, payload: dict) -> None:
        kind = payload.get("event")
        if kind == "config":
            interval = payload.get("interval")
            self._validator.set_trigger(str(payload.get("trigger", "")), interval)
            print(
                f"[flydvfs] sampler chip {payload.get('chip')} trigger {payload.get('trigger')} "
                f"interval {interval} restart_samples {payload.get('restart_samples')} "
                f"restart_seconds {payload.get('restart_seconds')}",
                flush=True,
            )
        elif kind == "restart":
            self._validator.session_restarted()
            reason = str(payload.get("reason", "restart"))
            self.restart_reasons[reason] = self.restart_reasons.get(reason, 0) + 1
            ms = payload.get("ms")
            if isinstance(ms, (int, float)) and not isinstance(ms, bool):
                self.max_restart_ms = ms if self.max_restart_ms is None else max(self.max_restart_ms, ms)
            print(
                f"[flydvfs] restart {reason} ms {ms} session_samples {payload.get('session_samples')}",
                flush=True,
            )
        elif kind == "stopped":
            print(f"[flydvfs] sampler stopped {payload.get('reason')}", flush=True)

    def _window(self, raw: bytes, payload: dict) -> None:
        self.received += 1
        self._windows.write(raw.decode("utf-8", "replace") + "\n")
        self._windows.flush()
        if not isinstance(payload, dict):
            self._reject("nonfinite")
            return
        reason = self._validator.check(payload, self._util.get())
        if reason is not None:
            self._reject(reason)
            return
        self.valid += 1
        with self._lock:
            self._latest = payload
            try:
                self._acc_bytes += float(payload["dram_bytes"])
                self._acc_s += (float(payload["end_ns"]) - float(payload["start_ns"])) * 1e-9
                self._acc_n += 1
            except (KeyError, TypeError, ValueError):
                pass
            self._seq += 1
            self._last_valid_at = time.perf_counter()

    def _reject(self, reason: str) -> None:
        first = reason not in self.reject_reasons
        self.reject_reasons[reason] = self.reject_reasons.get(reason, 0) + 1
        if first:
            print(f"[flydvfs] rejected window {reason}", flush=True)

    def latest(self) -> tuple[dict | None, int]:
        with self._lock:
            return (dict(self._latest) if self._latest is not None else None, self._seq)

    def drain(self) -> tuple[float, float, int]:
        """DRAM bytes, covered GPU seconds and valid windows since the last drain."""
        with self._lock:
            out = (self._acc_bytes, self._acc_s, self._acc_n)
            self._acc_bytes = 0.0
            self._acc_s = 0.0
            self._acc_n = 0
            return out

    def last_valid_at(self) -> float | None:
        with self._lock:
            return self._last_valid_at

    def close(self) -> None:
        self._stop.set()
        os.close(self._fd)
        self._thread.join(timeout=2.0)
        self._windows.close()


class _Cap:
    """SM limit currently in force. Unlocked means the catalog maximum."""

    def __init__(self, unlocked_mhz: int) -> None:
        self._lock = threading.Lock()
        self._mhz: int | None = None
        self.unlocked_mhz = unlocked_mhz

    def set_lock(self, mhz: int | None) -> None:
        with self._lock:
            self._mhz = mhz

    def cap_mhz(self) -> int:
        with self._lock:
            return self.unlocked_mhz if self._mhz is None else self._mhz


class _Trace:
    def __init__(self, nvml: Nvml, gpu: int, cap: _Cap, nvml_lock: threading.Lock, util: _Util) -> None:
        self._nvml = nvml
        self._gpu = gpu
        self._cap = cap
        self._nvml_lock = nvml_lock
        self._util = util
        self._util_failed = False
        self._stop = threading.Event()
        self._rows: list[tuple[float, float, int, int, int]] = []
        self.busy: list[tuple[float, int]] = []  # (t, sm MHz) while util >= 60 %
        self._t0 = time.perf_counter()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._sample()
        self._thread.start()

    def stop(self) -> list[tuple[float, float, int, int, int]]:
        self._stop.set()
        self._thread.join(timeout=1.0)
        self._sample()
        return list(self._rows)

    def _sample(self) -> None:
        try:
            with self._nvml_lock:
                power = self._nvml.power_watts(self._gpu)
                sm = self._nvml.current_sm_mhz(self._gpu)
                mem = self._nvml.current_mem_mhz(self._gpu)
                try:
                    util = self._nvml.gpu_utilization_percent(self._gpu)
                except NvmlError as exc:
                    if not self._util_failed:
                        print(f"[flydvfs] utilization sample failed: {exc}", flush=True)
                        self._util_failed = True
                    util = None
        except NvmlError as exc:
            print(f"[flydvfs] trace sample failed: {exc}", flush=True)
            return
        self._util.set(util)
        if util is not None and util >= 60:
            self.busy.append((time.perf_counter() - self._t0, sm))
        self._rows.append((time.perf_counter() - self._t0, power, sm, mem, self._cap.cap_mhz()))

    def now(self) -> float:
        return time.perf_counter() - self._t0

    def sustained_mhz(self, since: float, min_samples: int = 10) -> int | None:
        """Median SM clock over busy samples newer than `since` (trace seconds)."""
        clocks = sorted(mhz for t, mhz in list(self.busy) if t >= since)
        if len(clocks) < min_samples:
            return None
        return clocks[len(clocks) // 2]

    def _run(self) -> None:
        next_tick = time.perf_counter() + TRACE_INTERVAL_S
        while not self._stop.is_set():
            remaining = next_tick - time.perf_counter()
            if remaining > 0 and self._stop.wait(remaining):
                break
            self._sample()
            next_tick += TRACE_INTERVAL_S
            if next_tick < time.perf_counter():
                next_tick = time.perf_counter() + TRACE_INTERVAL_S


def _describe(fraction: float | None, sm: float | None, dram: float | None, mhz: int | None) -> str:
    if fraction is None or sm is None or dram is None:
        return "idle, clock unchanged"
    if mhz is None:
        return f"fraction {fraction:.2f}  sm {sm:.2f}  dram {dram:.2f}  -> unlock"
    return f"fraction {fraction:.2f}  sm {sm:.2f}  dram {dram:.2f}  -> cap {mhz} MHz"


def _snap(mhz: int, device) -> int:
    allowed = [c for c in (device.supported_sm_mhz or []) if device.sm_min_mhz <= c <= device.sm_max_mhz]
    mhz = max(device.sm_min_mhz, min(device.sm_max_mhz, int(round(mhz))))
    if not allowed:
        return mhz
    return min(allowed, key=lambda c: (abs(c - mhz), c))


# bece6f9 span position -> fraction of the sustained clock (FLYDVFS_REL_MAP "0.90:0.95,...")
def _rel_map() -> dict[float, float]:
    raw = os.environ.get("FLYDVFS_REL_MAP", "0.90:0.95,0.75:0.90,0.50:0.85,0.30:0.80")
    out = {}
    for item in raw.replace(";", ",").split(","):
        a, b = item.split(":")
        out[float(a)] = float(b)
    return out


def _relative_target(position: float | None, sustained: int, device) -> int | None:
    if position is None:
        return None
    frac = _rel_map().get(position, position)
    return _snap(frac * sustained, device)


class _Actuator:
    """Applies a level (fraction) as an SM cap of the sustained clock or a power limit."""

    def __init__(self, nvml: Nvml, lock: threading.Lock, gpu: int, device, cap: "_Cap", kind: str) -> None:
        self.nvml, self.lock, self.gpu, self.device, self.cap, self.kind = nvml, lock, gpu, device, cap, kind
        self.sustained: int = device.sm_max_mhz
        # 100 % = the limit in force when the run starts, not power.default_limit (code review #2)
        self.pl_default = nvml.power_limit_mw(gpu) if kind in ("pl", "both") else 0
        self.pl_min = nvml.power_limit_range_mw(gpu)[0] if kind in ("pl", "both") else 0
        self.current: float | None = None

    def describe(self, frac: float) -> str:
        if frac >= 1.0:
            return "unlocked"
        parts = []
        if self.kind in ("sm", "both"):
            parts.append(f"sm<={_snap(frac * self.sustained, self.device)}")
        if self.kind in ("pl", "both"):
            parts.append(f"pl={max(self.pl_min, int(frac * self.pl_default)) // 1000}W")
        return " ".join(parts)

    def apply(self, frac: float) -> None:
        if frac == self.current:
            return
        with self.lock:
            if self.kind in ("sm", "both"):
                if frac >= 1.0:
                    self.nvml.unlock_sm_clock(self.gpu)
                    self.cap.set_lock(None)
                else:
                    mhz = _snap(frac * self.sustained, self.device)
                    self.nvml.lock_sm_clock(self.gpu, mhz)
                    self.cap.set_lock(mhz)
            if self.kind in ("pl", "both"):
                mw = self.pl_default if frac >= 1.0 else max(self.pl_min, int(frac * self.pl_default))
                self.nvml.set_power_limit_mw(self.gpu, mw)
        self.current = frac


def _probe_loop(process, nvml, nvml_lock, gpu, device, samples, trace, cap, delay_s, window_s, output_dir) -> int:
    """Measure-and-adapt loop. Returns the number of fail-safe unlocks."""
    cfg = ProbeConfig.from_env()
    kind = os.environ.get("FLYDVFS_ACTUATOR", "sm")
    settle_s = float(os.environ.get("FLYDVFS_SETTLE_S", "0.3"))
    act = _Actuator(nvml, nvml_lock, gpu, device, cap, kind)
    ctl = ProbeController(cfg)
    print(f"[flydvfs] probe actuator {kind} budget {cfg.budget} levels {cfg.levels} ref_every {cfg.ref_every}", flush=True)
    log = (output_dir / "decisions.csv").open("w")
    log.write("t,applied_frac,next_frac,rate_gbs,power_w,windows,sustained_mhz,setting,reason\n")
    end = time.perf_counter() + delay_s
    while process.poll() is None and time.perf_counter() < end:
        time.sleep(0.1)
    failsafe = 0
    applied = 0
    act.apply(1.0)
    samples.drain()
    have_sustained = False
    while process.poll() is None:
        with nvml_lock:
            e0 = nvml.total_energy_mj(gpu)
        t0 = time.perf_counter()
        tt0 = trace.now()
        time.sleep(window_s)
        with nvml_lock:
            e1 = nvml.total_energy_mj(gpu)
        t1 = time.perf_counter()
        dram, covered, n = samples.drain()
        power = (e1 - e0) / 1000.0 / max(1e-6, t1 - t0)
        last_valid = samples.last_valid_at()
        if applied != 0 and (last_valid is None or t1 - last_valid >= FAILSAFE_S):
            act.apply(1.0)
            applied = 0
            ctl.level = 0
            failsafe += 1
            print("[flydvfs] no valid window for 3 s, unlocked", flush=True)
            continue
        if n == 0 or covered < 0.4 * window_s:
            log.write(f"{trace.now():.2f},{ctl.cfg.levels[applied]},,,{power:.1f},{n},{act.sustained},{act.describe(ctl.cfg.levels[applied])},no samples\n")
            continue
        rate = dram / covered
        if applied == 0:
            s = trace.sustained_mhz(tt0, min_samples=3)
            if s:
                if not have_sustained:
                    act.sustained = s
                    have_sustained = True
                else:
                    act.sustained = int(round(0.8 * act.sustained + 0.2 * s))
            if not have_sustained:
                log.write(f"{trace.now():.2f},1.0,1.0,{rate / 1e9:.1f},{power:.1f},{n},,unlocked,measuring sustained\n")
                continue
        nxt = ctl.observe(t1, applied, rate, power)
        frac = ctl.cfg.levels[nxt]
        log.write(
            f"{trace.now():.2f},{ctl.cfg.levels[applied]},{frac},{rate / 1e9:.1f},{power:.1f},{n},{act.sustained},"
            f"{act.describe(frac)},{ctl.last_reason}\n"
        )
        log.flush()
        if nxt != applied:
            try:
                act.apply(frac)
            except NvmlError as exc:
                print(f"[flydvfs] actuation failed: {exc}", flush=True)
                continue
            applied = nxt
            if settle_s > 0:
                time.sleep(settle_s)
            samples.drain()
    log.close()
    return failsafe


def _sustrel_loop(process, nvml, nvml_lock, gpu, device, trace, cap, delay_s, output_dir) -> None:
    """NVML-only controller (no CUPTI injection): after the delay, measure the sustained SM clock
    (median clock while NVML util >= 60 %) for FLYDVFS_MEASURE_S seconds unlocked, then cap the SM
    clock at FLYDVFS_FRAC x sustained. FLYDVFS_FRAC=1.0 never caps (tool-overhead observer)."""
    frac = float(os.environ.get("FLYDVFS_FRAC", "0.90"))
    measure_s = float(os.environ.get("FLYDVFS_MEASURE_S", "10"))
    log = (output_dir / "decisions.csv").open("w")
    log.write("t,frac,sustained_mhz,target_mhz,reason\n")
    end = time.perf_counter() + delay_s
    while process.poll() is None and time.perf_counter() < end:
        time.sleep(0.1)
    t_start = trace.now()
    sustained = None
    while process.poll() is None:
        time.sleep(0.5)
        if trace.now() - t_start < measure_s:
            continue
        sustained = trace.sustained_mhz(t_start, min_samples=20)
        if sustained:
            break
        if trace.now() - t_start > 120:
            break
    if sustained is None:
        sustained = device.sm_max_mhz
        log.write(f"{trace.now():.2f},{frac},{sustained},,no busy samples, using catalog max\n")
    target = None if frac >= 1.0 else _snap(frac * sustained, device)
    print(f"[flydvfs] sustrel sustained {sustained} MHz frac {frac} -> cap {target}", flush=True)
    log.write(f"{trace.now():.2f},{frac},{sustained},{target or ''},applied\n")
    log.close()
    if target is not None and process.poll() is None:
        with nvml_lock:
            nvml.lock_sm_clock(gpu, target)
        cap.set_lock(target)
    while process.poll() is None:
        time.sleep(0.5)


def _phase_loop(process, nvml, nvml_lock, gpu, device, trace, cap, delay_s, output_dir, phase_path) -> None:
    """grokbot dynamic prefill/decode controller (no PM sampling). The injected sampler counts
    eager kernel launches and their CTAs (grid size scales with the tokens in a step; CUDA-graph
    decode steps add almost no eager CTAs). Prefill = eager CTA rate well above a low percentile
    of the recent rate. After the delay the sustained SM clock is measured unlocked (as sustrel);
    then decode runs at FLYDVFS_LO_FRAC x sustained and prefill at FLYDVFS_HI_FRAC x sustained
    (>= 1.0 = unlocked). LO=HI=1.0 never caps (observer for the detector's own overhead)."""
    import collections
    lo_frac = float(os.environ.get("FLYDVFS_LO_FRAC", "0.85"))
    hi_frac = float(os.environ.get("FLYDVFS_HI_FRAC", "1.0"))
    measure_s = float(os.environ.get("FLYDVFS_MEASURE_S", "5"))
    # grokbot p3: reference = median eager CTA rate over BUSY samples (rate > 0). p1/p2 used the
    # 10th percentile over all samples, which is 0 whenever the history has idle time -> ref=1 and
    # everything looked like prefill. On the 5090 2B run decode is ~20M CTA/s, prefill bursts 50-67M.
    enter_x = float(os.environ.get("FLYDVFS_PH_ENTER", "2.0"))
    exit_x = float(os.environ.get("FLYDVFS_PH_EXIT", "1.4"))
    dwell_s = float(os.environ.get("FLYDVFS_PH_DWELL_S", "0.3"))
    hist_s = float(os.environ.get("FLYDVFS_PH_HIST_S", "60"))
    pct = float(os.environ.get("FLYDVFS_PH_PCT", "0.10"))
    log = (output_dir / "decisions.csv").open("w")
    log.write("t,phase,cta_rate,ref_rate,target_mhz,reason\n")
    end = time.perf_counter() + delay_s
    while process.poll() is None and time.perf_counter() < end:
        time.sleep(0.1)
    t_start = trace.now()
    sustained = None
    while process.poll() is None:
        time.sleep(0.5)
        if trace.now() - t_start < measure_s:
            continue
        sustained = trace.sustained_mhz(t_start, min_samples=20)
        if sustained or trace.now() - t_start > 120:
            break
    if not sustained:
        sustained = device.sm_max_mhz
        log.write(f"{trace.now():.2f},,,,,no busy samples, using catalog max\n")
    lo = None if lo_frac >= 1.0 else _snap(lo_frac * sustained, device)
    hi = None if hi_frac >= 1.0 else _snap(hi_frac * sustained, device)
    print(f"[flydvfs] phase sustained {sustained} MHz decode {lo} prefill {hi}", flush=True)
    log.write(f"{trace.now():.2f},init,,,{lo or ''},sustained={sustained} lo_frac={lo_frac} hi_frac={hi_frac}\n")
    log.flush()

    def apply(target):
        if process.poll() is not None:
            return
        with nvml_lock:
            if target is None:
                nvml.unlock_sm_clock(gpu)
            else:
                nvml.lock_sm_clock(gpu, target)
        cap.set_lock(target)

    phase = "decode"
    apply(lo)
    switches = 0
    last_switch = -1e9
    hist = collections.deque()
    prev = None
    fh = None
    buf = ""
    # grokbot fix (p2): lines written before the controller starts (delay + measure) only warm
    # the history; replaying them would fire stale switches back-to-back.
    warm = True
    durations = {"prefill": [], "decode": []}
    phase_t0 = None
    while process.poll() is None:
        if fh is None:
            try:
                fh = open(phase_path)
            except OSError:
                time.sleep(0.1)
                continue
        chunk = fh.read()
        if not chunk:
            warm = False
            time.sleep(0.02)
            continue
        buf += chunk
        *lines, buf = buf.split("\n")
        for line in lines:
            parts = line.split()
            if len(parts) != 4:
                continue
            t, launches, ctas, graphs = float(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
            if prev is None or t <= prev[0]:
                prev = (t, ctas)
                continue
            rate = (ctas - prev[1]) / (t - prev[0])
            prev = (t, ctas)
            hist.append((t, rate))
            while hist and hist[0][0] < t - hist_s:
                hist.popleft()
            if phase_t0 is None:
                phase_t0 = t
            if len(hist) < 20 or warm:
                continue
            busy = sorted(r for _, r in hist if r > 0)
            if len(busy) < 20:
                continue
            ref = max(busy[len(busy) // 2], 1.0)
            want = phase
            if phase == "decode" and rate > enter_x * ref:
                want = "prefill"
            elif phase == "prefill" and rate < exit_x * ref:
                want = "decode"
            if want != phase and t - last_switch >= dwell_s:
                durations[phase].append(t - phase_t0)
                phase_t0 = t
                phase = want
                last_switch = t
                switches += 1
                target = hi if phase == "prefill" else lo
                try:
                    apply(target)
                except NvmlError as exc:
                    print(f"[flydvfs] phase lock failed: {exc}", flush=True)
                log.write(f"{trace.now():.2f},{phase},{rate:.0f},{ref:.0f},{target or ''},switch t_mono={t:.3f}\n")
                log.flush()
    if phase_t0 is not None and prev is not None:
        durations[phase].append(prev[0] - phase_t0)
    import json as _json, statistics as _st
    stats = {"switches": switches, "dwell_s": dwell_s, "enter_x": enter_x, "exit_x": exit_x}
    for k, v in durations.items():
        stats[k] = {"n": len(v), "total_s": round(sum(v), 2),
                    "median_s": round(_st.median(v), 3) if v else None, "max_s": round(max(v), 2) if v else None}
    tot = sum(stats[k]["total_s"] for k in durations) or 1.0
    stats["prefill_frac"] = round(stats["prefill"]["total_s"] / tot, 4)
    (output_dir / "phase_stats.json").write_text(_json.dumps(stats, indent=1))
    log.write(f"{trace.now():.2f},end,,,,switches={switches}\n")
    log.close()
    print(f"[flydvfs] phase switches {switches}", flush=True)


def run_application(
    command: list[str],
    gpu: int,
    delay_s: float,
    cap_window_s: float,
    sample_ms: float,
    output_dir: Path | None = None,
) -> int:
    if delay_s < 0 or cap_window_s <= 0 or sample_ms <= 0:
        raise ValueError("delay must be >= 0 and cap-window and sample-ms must be positive")
    library = ensure_sampler()
    with Nvml() as nvml:
        device = nvml.read_device(gpu)
        if not device.supported_clocks_available:
            raise NvmlError("supported SM clocks are unavailable, so a lock would be invented")
        bus_bits = memory_bus_width_bits(gpu, nvml)
        # the power limit in force at start; the pl actuator scales it and the exit path restores it (code review #2:
        # restoring power.default_limit silently changed a limit an admin had set)
        start_power_limit_mw = nvml.power_limit_mw(gpu) if os.environ.get("FLYDVFS_ACTUATOR", "sm") in ("pl", "both") else None
        peak = dram_peak_bytes_per_s(device.mem_max_mhz, bus_bits)
        # GPU-time windows are nanoseconds. The cycle count remains for the SYSCLK fallback.
        interval_ns = max(1, int(round(sample_ms * 1_000_000)))
        interval_cycles = max(1, int(device.sm_max_mhz * 1000 * sample_ms))
        print(
            f"GPU {device.index}: {device.name}  "
            f"SM {device.sm_min_mhz}..{device.sm_max_mhz} MHz  "
            f"DRAM peak {peak / 1e9:.0f} GB/s  "
            f"sample {sample_ms:.0f} ms"
        )
        if output_dir is None:
            output_dir = Path("flydvfs-results") / time.strftime("%Y%m%d_%H%M%S")
        output_dir.mkdir(parents=True, exist_ok=True)
        cap = _Cap(device.sm_max_mhz)
        nvml_lock = threading.Lock()
        util = _Util()
        validator = SampleValidator(sample_ms / 1000.0, peak)
        trace = _Trace(nvml, gpu, cap, nvml_lock, util)
        fifo_dir = tempfile.mkdtemp(prefix="flydvfs-")
        fifo = os.path.join(fifo_dir, "samples")
        os.mkfifo(fifo)
        samples = _Samples(fifo, validator, output_dir / "windows.jsonl", util)
        env = os.environ.copy()
        if os.environ.get("FLYDVFS_POLICY", "fraction") != "sustrel":
            env["CUDA_INJECTION64_PATH"] = str(library)
        env["FLYDVFS_SAMPLE_PATH"] = fifo
        phase_path = output_dir / "phase.txt"
        if os.environ.get("FLYDVFS_POLICY", "fraction") == "phase":
            env["FLYDVFS_PHASE"] = "1"
            env["FLYDVFS_PHASE_PATH"] = str(phase_path)
        env["FLYDVFS_GPU"] = str(gpu)
        env["FLYDVFS_INTERVAL_NS"] = str(interval_ns)
        env["FLYDVFS_INTERVAL_CYCLES"] = str(interval_cycles)
        process = None
        locked: int | None = None
        level_hold = LevelHold()
        seen = 0
        failsafe_unlocks = 0
        hold_until = time.perf_counter() + delay_s
        policy = os.environ.get("FLYDVFS_POLICY", "fraction")
        sustained: int | None = None
        print(f"[flydvfs] policy {policy}", flush=True)
        trace.start()
        try:
            process = subprocess.Popen(command, env=env)
            if policy == "sustrel":
                _sustrel_loop(process, nvml, nvml_lock, gpu, device, trace, cap, delay_s, output_dir)
            elif policy == "phase":
                _phase_loop(process, nvml, nvml_lock, gpu, device, trace, cap, delay_s, output_dir, phase_path)
            elif policy == "probe":
                failsafe_unlocks = _probe_loop(
                    process, nvml, nvml_lock, gpu, device, samples, trace, cap, delay_s, cap_window_s, output_dir,
                )
            while policy not in ("probe", "sustrel", "phase") and process.poll() is None:
                if locked is not None:
                    last_valid = samples.last_valid_at()
                    stale = last_valid is None or time.perf_counter() - last_valid >= FAILSAFE_S
                    if stale:
                        try:
                            with nvml_lock:
                                nvml.unlock_sm_clock(gpu)
                        except NvmlError as exc:
                            print(f"[flydvfs] fail-safe unlock failed: {exc}", flush=True)
                        else:
                            cap.set_lock(None)
                            locked = None
                            level_hold.reset()
                            failsafe_unlocks += 1
                            print("[flydvfs] no valid window for 3 s, unlocked", flush=True)
                if time.perf_counter() < hold_until:
                    time.sleep(0.05)
                    continue
                sample, seq = samples.latest()
                if sample is None or seq <= seen or "sm_elapsed" not in sample:
                    time.sleep(0.05)
                    continue
                last_valid = samples.last_valid_at()
                if last_valid is None or time.perf_counter() - last_valid >= FAILSAFE_S:
                    time.sleep(0.05)
                    continue
                seen = seq
                window_s = (sample["end_ns"] - sample["start_ns"]) * 1e-9
                parts = window_throughputs(
                    sample["sm_active"], sample["sm_elapsed"], sample["dram_bytes"], window_s, peak
                )
                if parts is None:
                    print("[flydvfs] sample could not be converted, clock unchanged")
                    hold_until = time.perf_counter() + cap_window_s
                    continue
                sm, dram = parts
                fraction = compute_fraction(sm, dram)
                if fraction is None:
                    print("[flydvfs] " + _describe(fraction, sm, dram, None))
                    hold_until = time.perf_counter() + cap_window_s
                    continue
                position = level_hold.update(fraction)
                if policy == "relative":
                    if sustained is None:
                        sustained = trace.sustained_mhz(max(0.0, trace.now() - 15.0)) or device.sm_max_mhz
                        print(f"[flydvfs] sustained clock {sustained} MHz", flush=True)
                    target = _relative_target(position, sustained, device)
                else:
                    target = position_to_sm_mhz(
                        position,
                        device.sm_min_mhz,
                        device.sm_max_mhz,
                        device.supported_sm_mhz or None,
                    )
                print("[flydvfs] " + _describe(fraction, sm, dram, target))
                if target != locked:
                    with nvml_lock:
                        if target is None:
                            nvml.unlock_sm_clock(gpu)
                        else:
                            nvml.lock_sm_clock(gpu, target)
                    cap.set_lock(target)
                    locked = target
                hold_until = time.perf_counter() + cap_window_s
        finally:
            # code review #9: unlock and restore the power limit first, then stop the application, and only then write
            # the trace and draw figures, so an interrupted run never leaves vLLM running capped while matplotlib works.
            try:
                with nvml_lock:
                    nvml.unlock_sm_clock(gpu)
                    if start_power_limit_mw is not None:
                        nvml.set_power_limit_mw(gpu, start_power_limit_mw)
            except NvmlError as exc:
                print(f"[flydvfs] unlock failed: {exc}")
            if process is not None and process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            rows = trace.stop()
            trace_path = output_dir / "trace.csv"
            try:
                write_trace(trace_path, rows)
                print(f"[flydvfs] trace {trace_path} ({len(rows)} samples)")
                if len(rows) >= 2:
                    power_path, frequency_path = plot_run(output_dir, rows)
                    print(f"[flydvfs] power {power_path}")
                    print(f"[flydvfs] frequency {frequency_path}")
            except Exception as exc:
                print(f"[flydvfs] could not write the trace figures: {exc}")
            try:
                samples.close()
                health = {
                    "windows_received": samples.received,
                    "windows_valid": samples.valid,
                    "reject_reasons": samples.reject_reasons,
                    "restart_reasons": samples.restart_reasons,
                    "max_restart_ms": samples.max_restart_ms,
                    "failsafe_unlocks": failsafe_unlocks,
                }
                health_path = output_dir / "sampler_health.json"
                health_path.write_text(json.dumps(health, indent=2) + "\n")
                print(f"[flydvfs] sampler health {health_path} {json.dumps(health)}", flush=True)
            except Exception as exc:
                print(f"[flydvfs] could not write sampler health: {exc}", flush=True)
            os.unlink(fifo)
            os.rmdir(fifo_dir)
        if process is None or process.returncode is None:
            return 1
        return process.returncode
