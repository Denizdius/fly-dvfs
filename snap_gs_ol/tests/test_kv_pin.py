#!/usr/bin/env python3
"""KV pin: with GS_KV_CACHE_BYTES set, vllm.LLM passes kv_cache_memory_bytes to the engine; without it nothing changes. Needs vLLM, no GPU."""
import os, subprocess, sys
from pathlib import Path
HOOK = Path(__file__).resolve().parents[1] / "flydvfs_gs/hook"
CODE = """
import vllm, vllm.entrypoints.llm as m
from vllm import LLM
class Got(Exception): pass
def fake(**kw): raise Got(kw.get("kv_cache_memory_bytes"), kw.get("gpu_memory_utilization"))
m.EngineArgs = fake
try: LLM(model="x", gpu_memory_utilization=0.68, seed=42, trust_remote_code=True, language_model_only=True, max_model_len=2560)
except Got as g: print("RESULT", vllm.__version__, *g.args)
"""
for v in ("", "2834678415"):
    env = dict(os.environ, PYTHONPATH=str(HOOK), FLYDVFS_HOOK_SOCK="/tmp/none.sock", GS_KV_CACHE_BYTES=v, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run([sys.executable, "-c", CODE], env=env, capture_output=True, text=True, timeout=300)
    r = [x for x in p.stdout.splitlines() if x.startswith("RESULT")]
    assert r, p.stderr[-3000:]
    print(repr(v), r[0]); assert r[0].split()[-2:] == [v or "None", "0.68"], r
print("KV pin test OK")
