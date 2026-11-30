"IPython shell adapter and Jupyter comm integration for ipymini."

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError, version as _version

from .comms import *
from .shell import *

__version__ = "0.0.0"
try: __version__ = _version("ipymini-shell")
except _PackageNotFoundError: pass
