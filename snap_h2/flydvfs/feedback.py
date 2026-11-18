"""grokbot h1: scheduler-hook + NVML energy-feedback controller (fork only, no CUPTI).

Inputs: (1) one datagram per vLLM scheduler step from flydvfs/hook/sitecustomize.py
(scheduled tokens, decode sequences, requests, context sum), (2) NVML total energy counter.
Every window (cap-window seconds) the steps seen are summarised and the window is put in a
bucket (phase by prefill-token share x decode batch bin x context bin). Per bucket the controller
keeps EWMA estimates of energy per token (J/tok) and time per token (s/tok = window / tokens) for
each SM level (fraction of the sustained clock measured unlocked at start). It hill-climbs down
from 1.0 while the slowdown vs the bucket's unlocked level stays under FLYDVFS_FB_SLOW, exploits
the lowest-J/tok feasible level, explores a neighbour with probability FLYDVFS_FB_EPS and refreshes
the unlocked reference every FLYDVFS_FB_REF_EVERY windows of that bucket.
FLYDVFS_FB_OBSERVE=1 runs everything but never changes a clock (overhead observer).
FLYDVFS_START=hook (default) starts control at the first scheduler step; =delay uses --delay."""

from __future__ import annotations

import json
import os
import random
import select
import socket
import struct
import threading
import time
from pathlib import Path

FMT = struct.Struct("<dQIIIQ")
FMT2 = struct.Struct("<dQIIIQII")


class HookReceiver:
    def __init__(self, path: str) -> None:
        self.path = path
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
        except OSError:
            pass
        self.sock.bind(path)
        self.sock.setblocking(False)
        self.lock = threading.Lock()
        self.pending: list[tuple] = []
        self.first_t: float | None = None
        self.first_wall: float | None = None
        self.received = 0
        self.last_seq = 0
        self.gaps = 0
        self.max_tokens = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            r, _, _ = select.select([self.sock], [], [], 0.1)
            if not r:
                continue
            while True:
                try:
                    data = self.sock.recv(64)
                except BlockingIOError:
                    break
                except OSError:
                    return
                if len(data) == FMT2.size:
                    msg = FMT2.unpack(data)
                elif len(data) == FMT.size:
                    msg = FMT.unpack(data) + (0, 0)
                else:
                    continue
                with self.lock:
                    if self.first_t is None:
                        self.first_t = msg[0]
                        self.first_wall = time.monotonic()
                    self.received += 1
                    if self.last_seq and msg[1] > self.last_seq + 1:
                        self.gaps += msg[1] - self.last_seq - 1
                    self.last_seq = max(self.last_seq, msg[1])
                    self.pending.append(msg)

    def take(self) -> list[tuple]:
        with self.lock:
            out, self.pending = self.pending, []
        return out

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1)
        self.sock.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


def _bin(x: float, edges: list[float]) -> int:
    for i, e in enumerate(edges):
        if x <= e:
            return i
    return len(edges)


def summarise(msgs: list[tuple]) -> dict:
    steps = len(msgs)
    tokens = sum(m[2] for m in msgs)
    decode = sum(m[3] for m in msgs)
    reqs = sum(m[4] for m in msgs)
    ctx = sum(m[5] for m in msgs)
    return {
        "steps": steps, "tokens": tokens, "decode": decode, "prefill_tok": tokens - decode,
        "mean_reqs": reqs / steps if steps else 0.0, "mean_ctx": ctx / reqs if reqs else 0.0,
    }


def bucket_of(s: dict) -> str:
    share = s["prefill_tok"] / s["tokens"] if s["tokens"] else 0.0
    phase = "P" if share > 0.5 else ("M" if share > 0.1 else "D")
    b = _bin(s["mean_reqs"], [16, 96])
    c = _bin(s["mean_ctx"], [1024, 4096])
    return f"{phase}b{b}c{c}"


class Bucket:
    def __init__(self, levels: list[float], alpha: float) -> None:
        self.levels = levels
        self.alpha = alpha
        self.jpt = [None] * len(levels)
        self.spt = [None] * len(levels)
        self.n = [0] * len(levels)
        self.windows = 0
        self.since_ref = 0

    def update(self, i: int, jpt: float, spt: float) -> None:
        a = self.alpha if self.n[i] else 1.0
        self.jpt[i] = jpt if self.jpt[i] is None else (1 - a) * self.jpt[i] + a * jpt
        self.spt[i] = spt if self.spt[i] is None else (1 - a) * self.spt[i] + a * spt
        self.n[i] += 1
        self.windows += 1
        self.since_ref = 0 if i == 0 else self.since_ref + 1

    def choose(self, cur: int, slow: float, eps: float, ref_every: int, min_n: int) -> tuple[int, str]:
        if self.n[0] < min_n:
            return 0, "reference"
        if self.since_ref >= ref_every:
            return 0, "refresh reference"
        lim = (1.0 + slow) * self.spt[0]
        feas = [i for i in range(len(self.levels)) if self.n[i] >= min_n and self.spt[i] <= lim]
        if self.n[cur] < min_n and (cur == 0 or cur - 1 in feas):
            return cur, "sampling"
        best = min(feas, key=lambda i: self.jpt[i]) if feas else 0
        low = max(feas) if feas else 0
        nxt = low + 1
        if nxt < len(self.levels) and self.n[nxt] < min_n and self.jpt[low] <= self.jpt[0] * 1.02:
            return nxt, "descend"
        if random.random() < eps:
            j = max(0, min(len(self.levels) - 1, best + random.choice((-1, 1))))
            return j, "explore"
        return best, "exploit"

    def to_json(self) -> dict:
        return {"levels": self.levels, "n": self.n, "windows": self.windows,
                "jpt": [None if v is None else round(v, 5) for v in self.jpt],
                "spt": [None if v is None else round(v, 7) for v in self.spt]}


def measure_switch_latency(nvml, nvml_lock, gpu, target_mhz: int, sustained: int, timeout_s: float = 1.5) -> dict:
    """Lock to target and poll the SM clock every ~2 ms until it is within 30 MHz; then unlock and
    poll until >= 97 % of sustained. Run while the GPU is busy."""
    res = {}
    t0 = time.perf_counter()
    with nvml_lock:
        nvml.lock_sm_clock(gpu, target_mhz)
    t_call = time.perf_counter() - t0
    while time.perf_counter() - t0 < timeout_s:
        with nvml_lock:
            mhz = nvml.current_sm_mhz(gpu)
        if mhz <= target_mhz + 30:
            break
        time.sleep(0.002)
    res["down_ms"] = round(1000 * (time.perf_counter() - t0), 1)
    res["down_call_ms"] = round(1000 * t_call, 2)
    res["down_reached_mhz"] = mhz
    t0 = time.perf_counter()
    with nvml_lock:
        nvml.unlock_sm_clock(gpu)
    t_call = time.perf_counter() - t0
    while time.perf_counter() - t0 < timeout_s:
        with nvml_lock:
            mhz = nvml.current_sm_mhz(gpu)
        if mhz >= 0.97 * sustained:
            break
        time.sleep(0.002)
    res["up_ms"] = round(1000 * (time.perf_counter() - t0), 1)
    res["up_call_ms"] = round(1000 * t_call, 2)
    res["up_reached_mhz"] = mhz
    return res


def feedback_loop(process, nvml, nvml_lock, gpu, device, trace, cap, delay_s, window_s, output_dir: Path,
                  hook: HookReceiver, t_launch: float) -> None:
    from flydvfs.control import _snap

    observe = os.environ.get("FLYDVFS_FB_OBSERVE", "0") == "1"
    start_mode = os.environ.get("FLYDVFS_START", "hook")
    measure_s = float(os.environ.get("FLYDVFS_MEASURE_S", "5"))
    slow = float(os.environ.get("FLYDVFS_FB_SLOW", "0.05"))
    eps = float(os.environ.get("FLYDVFS_FB_EPS", "0.1"))
    ref_every = int(os.environ.get("FLYDVFS_FB_REF_EVERY", "12"))
    min_n = int(os.environ.get("FLYDVFS_FB_MIN_N", "2"))
    alpha = float(os.environ.get("FLYDVFS_FB_ALPHA", "0.4"))
    min_tok = int(os.environ.get("FLYDVFS_FB_MIN_TOK", "50"))
    levels = [float(x) for x in os.environ.get("FLYDVFS_FB_LEVELS", "1.0,0.95,0.9,0.85,0.8,0.75,0.7").split(",")]
    random.seed(int(os.environ.get("FLYDVFS_FB_SEED", "1")))
    summary: dict = {"observe": observe, "start_mode": start_mode, "slow": slow, "eps": eps, "levels": levels,
                     "window_s": window_s, "ref_every": ref_every}

    # 1) start trigger
    if start_mode == "delay":
        end = time.monotonic() + delay_s
        while process.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
    else:
        while process.poll() is None and hook.first_t is None:
            time.sleep(0.02)
    t_ctl = time.monotonic()
    summary["control_start_after_launch_s"] = round(t_ctl - t_launch, 2)
    print(f"[flydvfs] fb start ({start_mode}) {t_ctl - t_launch:.1f} s after launch", flush=True)

    # 2) sustained clock, unlocked
    t_start = trace.now()
    sustained = None
    while process.poll() is None:
        time.sleep(0.25)
        if trace.now() - t_start < measure_s:
            continue
        sustained = trace.sustained_mhz(t_start, min_samples=20)
        if sustained or trace.now() - t_start > 120:
            break
    if not sustained:
        sustained = device.sm_max_mhz
    summary["sustained_mhz"] = sustained
    summary["sustained_ready_after_launch_s"] = round(time.monotonic() - t_launch, 2)
    targets = [None if f >= 1.0 else _snap(f * sustained, device) for f in levels]
    summary["targets_mhz"] = targets
    print(f"[flydvfs] fb sustained {sustained} MHz targets {targets} observe={observe}", flush=True)

    # 3) switch latency (fb arms only, while busy)
    settle_s = 0.15
    if not observe and process.poll() is None:
        try:
            lat = measure_switch_latency(nvml, nvml_lock, gpu, targets[-1] or sustained, sustained)
            summary["switch_latency"] = lat
            settle_s = min(0.4, max(0.05, max(lat["down_ms"], lat["up_ms"]) / 1000.0))
            print(f"[flydvfs] fb switch latency {lat}", flush=True)
        except Exception as exc:
            summary["switch_latency"] = {"error": str(exc)}
    summary["settle_s"] = settle_s

    log = (output_dir / "fb_decisions.csv").open("w")
    log.write("t,bucket,applied,next,energy_j,steps,tokens,prefill_tok,decode,mean_reqs,mean_ctx,power_w,jpt,spt,reason\n")
    buckets: dict[str, Bucket] = {}
    cur = 0
    switches = 0
    level_time = [0.0] * len(levels)

    def apply(i: int) -> None:
        if observe or process.poll() is not None:
            return
        with nvml_lock:
            if targets[i] is None:
                nvml.unlock_sm_clock(gpu)
            else:
                nvml.lock_sm_clock(gpu, targets[i])
        cap.set_lock(targets[i])

    hook.take()
    while process.poll() is None:
        with nvml_lock:
            e0 = nvml.total_energy_mj(gpu)
        t0 = time.monotonic()
        time.sleep(window_s)
        with nvml_lock:
            e1 = nvml.total_energy_mj(gpu)
        t1 = time.monotonic()
        msgs = [m for m in hook.take() if t0 <= m[0] <= t1]
        dt = t1 - t0
        level_time[cur] += dt
        energy = (e1 - e0) / 1000.0
        s = summarise(msgs)
        if s["tokens"] < min_tok:
            log.write(f"{trace.now():.2f},idle,{levels[cur]},{levels[cur]},{energy:.2f},{s['steps']},{s['tokens']},,,,,{energy / dt:.1f},,,idle\n")
            continue
        key = bucket_of(s)
        b = buckets.setdefault(key, Bucket(levels, alpha))
        # busy time = span of the steps seen (+ one mean step); idle tails at batch ends would
        # otherwise look like a slowdown of whatever level was applied
        busy = dt
        if s["steps"] >= 2:
            ts = [m[0] for m in msgs]
            span = max(ts) - min(ts)
            busy = min(dt, span * s["steps"] / (s["steps"] - 1))
        jpt = energy / s["tokens"]
        spt = busy / s["tokens"]
        if busy < 0.8 * dt:
            nxt, reason = cur, f"partial window busy={busy / dt:.2f}, not learned"
        else:
            b.update(cur, jpt, spt)
            nxt, reason = b.choose(cur, slow, eps, ref_every, min_n)
        log.write(
            f"{trace.now():.2f},{key},{levels[cur]},{levels[nxt]},{energy:.2f},{s['steps']},{s['tokens']},{s['prefill_tok']},"
            f"{s['decode']},{s['mean_reqs']:.1f},{s['mean_ctx']:.0f},{energy / dt:.1f},{jpt:.5f},{spt:.7f},{reason}\n"
        )
        log.flush()
        if nxt != cur:
            try:
                apply(nxt)
            except Exception as exc:
                print(f"[flydvfs] fb lock failed: {exc}", flush=True)
                continue
            cur = nxt
            switches += 1
            if not observe and settle_s > 0:
                time.sleep(settle_s)
            hook.take()
    log.close()
    summary["switches"] = switches
    summary["level_time_s"] = {str(levels[i]): round(v, 1) for i, v in enumerate(level_time)}
    summary["buckets"] = {k: v.to_json() for k, v in buckets.items()}
    summary["hook"] = {"received": hook.received, "seq_gaps": hook.gaps,
                       "first_step_after_launch_s": None if hook.first_wall is None else round(hook.first_wall - t_launch, 2)}
    (output_dir / "fb_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"[flydvfs] fb switches {switches} hook {summary['hook']}", flush=True)
