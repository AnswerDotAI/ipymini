"""Small, readable Jupyter kernel for Python with strong IPython parity.

Launch via `ipymini -f <connection_file>` (or `run_kernel(connection_file)` in Python) and use `sidecar` / `subshell` (re-exported from `kernmini`) to route out-of-band execution onto concurrent subshells.
"""
# - order: 1
# - title: Package entry points

__version__ = "0.1.32"

from kernmini import sidecar, subshell
from .kernel import *

__all__ = ["__version__", "run_kernel", "sidecar", "subshell"]
