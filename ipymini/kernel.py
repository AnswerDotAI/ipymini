"""Kernel entry point wiring `ipycore`'s `MiniShell` into `kernmini`'s protocol core.

`run_kernel` creates a single shared `ZMQInteractiveShell` on the first session factory call and returns lightweight `MiniShell` adapters for subsequent subshells.
"""
# - order: 2
# - title: Kernel runner

from kernmini import run_kernel as run_native
from .shell import make_shell_factory

__all__ = ["run_kernel", "make_shell_factory"]


def run_kernel(connection_file: str):
    "Run the `ipymini` Jupyter kernel against `connection_file` in its own process group."
    return run_native(connection_file, make_shell_factory(), own_process_group=True, subshells=True)
