"""Run TokenPowerBench. When FLYDVFS_TORCH_PROFILER_DIR is set, vLLM uses the PyTorch profiler for the generate call."""

import os
import sys


def _install_profiler():
    directory = os.environ.get("FLYDVFS_TORCH_PROFILER_DIR")
    if not directory:
        return
    os.makedirs(directory, exist_ok=True)
    from vllm import LLM
    from vllm.config import ProfilerConfig

    original_init = LLM.__init__

    def init(self, *args, **kwargs):
        kwargs["profiler_config"] = ProfilerConfig(
            profiler="torch",
            torch_profiler_dir=directory,
            torch_profiler_with_stack=False,
            torch_profiler_with_memory=False,
        )
        original_init(self, *args, **kwargs)

    def generate(self, *args, **kwargs):
        self.start_profile()
        try:
            return LLM._flydvfs_generate(self, *args, **kwargs)
        finally:
            self.stop_profile()

    LLM._flydvfs_generate = LLM.generate
    LLM.__init__ = init
    LLM.generate = generate


def main() -> int:
    _install_profiler()
    from tokenpowerbench.cli import main as bench_main

    return bench_main()


if __name__ == "__main__":
    sys.exit(main())
