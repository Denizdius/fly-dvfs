"""The shared mock GPU, power limited in prefill: the uncapped clock comes from <state>.nat, written by fake_app_pl.py."""
import os
from pathlib import Path
exec(compile((Path(__file__).resolve().parents[3] / "snap_gs/tests/mock/pynvml.py").read_text(), "mock", "exec"))


def _f():
    try: nat = int(Path(ST + ".nat").read_text())
    except Exception: nat = 2865
    l = _lock(); return min(nat, l) if l else nat
