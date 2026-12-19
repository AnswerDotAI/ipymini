"""Small, readable Jupyter kernel for Python powered by `ipycore` and `kernmini`.

Launch via `ipymini -f <connection_file>` (or `run_kernel(connection_file)` in Python) and use `sidecar` / `subshell` (re-exported from `kernmini`) to route out-of-band execution onto concurrent subshells.
"""
# - order: 1
# - title: Package entry points

from kernmini import sidecar, subshell
from .kernel import *

__all__ = ["run_kernel", "make_shell_factory", "sidecar", "subshell"]
