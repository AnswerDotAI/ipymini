"""Jupyter `comm` backend wiring `ipywidgets` and custom comms onto `ipymini`'s IOPub channel.

Importing this module registers `IpyminiComm` and `get_comm_manager` on the `comm` package so widgets publish outbound comm messages once `set_kernel` binds the active kernel.
"""
# - order: 2
# - title: Jupyter comms

from functools import lru_cache
import comm
from comm import base_comm

__all__ = ["IpyminiComm", "get_comm_manager", "set_kernel"]

_kernel = None


class IpyminiComm(base_comm.BaseComm):
    "`comm.base_comm.BaseComm` implementation publishing outbound comm messages over `ipymini`'s IOPub socket."
    def publish_msg(
        self,
        msg_type: str,                     # Jupyter comm message type (`'comm_open'`, `'comm_msg'`, `'comm_close'`)
        data: base_comm.MaybeDict = None,  # JSON-serializable comm payload
        metadata: base_comm.MaybeDict = None, # Optional message metadata
        buffers: base_comm.BuffersType = None,# Optional binary buffer sequence
        **keys,
    ) -> None:
        "Send a comm message on the bound kernel's IOPub channel (no-op if no kernel is bound)."
        kernel = _kernel
        if kernel is None: return
        content = dict(data=data or {}, comm_id=self.comm_id, **keys)
        kernel.iopub.send(msg_type, kernel.current_parent(), content=content, metadata=metadata or {}, ident=self.topic, buffers=buffers)


def set_kernel(
    kernel, # Running `kernmini` kernel instance (or `None` to unbind)
) -> None:
    "Bind the comm layer to a running kernel so outbound comms publish on its IOPub."
    global _kernel
    _kernel = kernel


@lru_cache
def get_comm_manager() -> base_comm.CommManager: # Process-wide singleton `CommManager`
    "Return the cached process-wide `comm.base_comm.CommManager`."
    return base_comm.CommManager()


def _create_comm(*args, **kwargs): return IpyminiComm(*args, **kwargs)


comm.create_comm = _create_comm
comm.get_comm_manager = get_comm_manager
