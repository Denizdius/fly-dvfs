"""vLLM scheduler hook (copied unchanged from snap_h7/flydvfs_h7/hook, origin h1). Loaded through PYTHONPATH in the application
started by `python -m flydvfs` when FLYDVFS_HOOK_SOCK is set. Patches
vllm.v1.core.sched.scheduler.Scheduler.schedule (it runs in the EngineCore process, where the
SchedulerOutput of every step is known before the forward pass is launched). For every step with
tokens it sends one 44-byte datagram to the controller's UNIX socket, non-blocking; when the
socket is full or missing the message is dropped (the engine never waits).
Message: <dQIIIQ = t_monotonic, seq, total_scheduled_tokens, decode_seqs (reqs with 1 token),
n_reqs, ctx_sum (sum over reqs of computed + scheduled tokens); h2: + n_waiting, n_running (<dQIIIQII, 44 bytes)."""
import os
import sys


def _chain_next_sitecustomize():
    # keep the image's own sitecustomize (Ubuntu /usr/lib/python3.12/sitecustomize.py)
    here = os.path.dirname(os.path.abspath(__file__))
    for d in sys.path:
        try:
            if not d or os.path.abspath(d) == here:
                continue
            f = os.path.join(d, "sitecustomize.py")
            if os.path.isfile(f):
                code = compile(open(f).read(), f, "exec")
                exec(code, {"__name__": "_flydvfs_chained_sitecustomize", "__file__": f})
                return
        except Exception:
            return


_chain_next_sitecustomize()

_SOCK = os.environ.get("FLYDVFS_HOOK_SOCK")
if _SOCK:
    try:
        import importlib.abc
        import importlib.machinery
        import socket
        import struct
        import time

        _TARGET = "vllm.v1.core.sched.scheduler"
        _FMT = struct.Struct("<dQIIIQII")
        _state = {"seq": 0, "sock": None, "drops": 0}

        def _send(out, sched=None):
            total = int(getattr(out, "total_num_scheduled_tokens", 0) or 0)
            if total <= 0:
                return
            nst = out.num_scheduled_tokens
            decode = 0
            for v in nst.values():
                if v == 1:
                    decode += 1
            ctx = total
            cached = getattr(out, "scheduled_cached_reqs", None)
            if cached is not None:
                nct = getattr(cached, "num_computed_tokens", None)
                if nct:
                    ctx += sum(nct)
            for r in getattr(out, "scheduled_new_reqs", ()) or ():
                ctx += int(getattr(r, "num_computed_tokens", 0) or 0)
            s = _state["sock"]
            if s is None:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                s.setblocking(False)
                _state["sock"] = s
            _state["seq"] += 1
            wq = getattr(sched, "waiting", None); rq = getattr(sched, "running", None)
            nw = len(wq) if wq is not None else 0; nr = len(rq) if rq is not None else 0
            try:
                s.sendto(_FMT.pack(time.monotonic(), _state["seq"], total, decode, len(nst), ctx, nw, nr), _SOCK)
            except OSError:
                _state["drops"] += 1

        def _patch(mod):
            cls = getattr(mod, "Scheduler", None)
            if cls is None or getattr(cls, "_flydvfs_hooked", False):
                return
            orig = cls.schedule

            def schedule(self, *args, **kwargs):
                out = orig(self, *args, **kwargs)
                try:
                    _send(out, self)
                except Exception:
                    _state["drops"] += 1
                return out

            schedule.__wrapped__ = orig
            cls.schedule = schedule
            cls._flydvfs_hooked = True
            print(f"[flydvfs-hook] patched {_TARGET}.Scheduler.schedule pid {os.getpid()} -> {_SOCK}",
                  file=sys.stderr, flush=True)

        # snap_gs_lc only: GS_KV_CACHE_BYTES pins the KV cache (vLLM kv_cache_memory_bytes), so every run of a shape gets the same size
        _KV_TARGET = "vllm.entrypoints.llm"
        _KV_BYTES = int(os.environ.get("GS_KV_CACHE_BYTES") or 0)

        def _patch_kv(mod):
            cls = mod.LLM
            if getattr(cls, "_flydvfs_kv", False):
                return
            orig = cls.__init__

            def __init__(self, *args, **kwargs):
                kwargs["kv_cache_memory_bytes"] = _KV_BYTES
                print(f"[flydvfs-hook] kv_cache_memory_bytes={_KV_BYTES}", file=sys.stderr, flush=True)
                orig(self, *args, **kwargs)

            __init__.__wrapped__ = orig
            cls.__init__ = __init__
            cls._flydvfs_kv = True

        class _Loader(importlib.abc.Loader):
            def __init__(self, inner, patch=None):
                self._inner = inner
                self._patch = patch or _patch

            def create_module(self, spec):
                return self._inner.create_module(spec)

            def exec_module(self, module):
                self._inner.exec_module(module)
                try:
                    self._patch(module)
                except Exception as exc:
                    print(f"[flydvfs-hook] patch failed: {exc}", file=sys.stderr, flush=True)

        class _Finder(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path, target=None):
                if name != _TARGET and not (_KV_BYTES and name == _KV_TARGET):
                    return None
                spec = importlib.machinery.PathFinder.find_spec(name, path)
                if spec is None or spec.loader is None:
                    return spec
                spec.loader = _Loader(spec.loader, _patch_kv if name == _KV_TARGET else _patch)
                return spec

        sys.meta_path.insert(0, _Finder())
    except Exception as _exc:  # never break the application
        print(f"[flydvfs-hook] disabled: {_exc}", file=sys.stderr, flush=True)
