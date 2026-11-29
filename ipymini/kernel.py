"""Kernel entry point wiring IPython's `MiniShell` into `kernmini`'s protocol core.

`run_kernel` creates a shared user namespace, instantiates the primary `MiniShell` singleton plus isolated subshell `MiniShell` instances on demand, and hands them to `kernmini.run_kernel`.
"""
# - order: 2
# - title: Kernel runner

from kernmini import run_kernel as run_native
from .shell import MiniShell

__all__ = ["run_kernel"]


def run_kernel(
    connection_file: str, # Path to the Jupyter JSON connection file
):
    "Run the `ipymini` Jupyter kernel against `connection_file` in its own process group."
    user_ns, first = {}, True
    def shell_factory():
        nonlocal first
        shell = MiniShell(request_input=lambda *_: "", user_ns=user_ns, use_singleton=first)
        first = False
        return shell
    return run_native(connection_file, shell_factory, own_process_group=True)
