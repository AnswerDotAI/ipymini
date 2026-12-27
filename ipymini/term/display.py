"""Live IO sink and display metadata hook for `ipymini`.

`full_metadata` is registered on `Shell` via `shell.register_metadata(object, full_metadata)`. `LiveSink` routes `ipycore`'s ContextVar stdout, stderr, stdin, display, result, and clear events live through `kernmini`.
"""
# - order: 1
# - title: Live IO sink and display metadata

import inspect, logging

from ipycore.io import IOSink

from .streams import LineBuffer, MiniStream

__all__ = ["LiveSink", "full_metadata"]

log = logging.getLogger("ipymini.term")


def full_metadata(obj, data: dict, metadata: dict) -> dict:
    "Mark the output as full if the object or its plain-text representation has `full = True`."
    if any(inspect.getattr_static(o, 'full', False) is True for o in (obj, data.get('text/plain'))): return {**metadata, 'full': True}
    return metadata


class LiveSink(IOSink):
    "Per-execution live `IOSink` streaming stdout, stderr, stdin, displays, and results to `kernmini`."

    handles_display = True

    def __init__(self,
        kernel, # Active `kernmini` kernel handle supplying `stream`, `request_input`, and `iopub`
        *,
        silent: bool = False, # Suppress live stream, display, and result emission
        allow_stdin: bool = False, # Allow `input()` and `getpass()` prompts via `kernel.request_input`
    ):
        self.kernel = kernel
        self.silent = bool(silent)
        self.buffer = None if self.silent else LineBuffer(kernel.stream)
        self.stdout = None if self.silent else MiniStream("stdout", self.buffer)
        self.stderr = None if self.silent else MiniStream("stderr", self.buffer)
        self.stdin = self._read_stdin if allow_stdin else None

    def _read_stdin(self, prompt: str = "", password: bool = False) -> str:
        self.flush()
        return self.kernel.request_input(prompt, password)

    def flush(self):
        "Flush buffered live stdout and stderr streams, logging any delivery error."
        if self.buffer is None: return
        try: self.buffer.flush()
        except Exception: log.warning("failed flushing streams", exc_info=True)

    def _send(self, msg_type: str, content: dict, buffers=None):
        if self.silent: return
        self.flush()
        self.kernel.iopub.send(msg_type, content=content, buffers=buffers)

    def display(self,
        data: dict, # MIME-type keyed display bundle
        metadata: dict | None = None, # Optional MIME-type keyed metadata
        transient: dict | None = None, # Optional transient display fields such as `display_id`
        update: bool = False, # True to emit an `update_display_data` event instead of `display_data`
        buffers=None, # Optional binary buffer frames
    ):
        msg_type = "update_display_data" if update else "display_data"
        self._send(msg_type, dict(data=data or {}, metadata=metadata or {}, transient=transient or {}), buffers=buffers)

    def result(self,
        data: dict, # MIME-type keyed result bundle
        metadata: dict | None = None, # Optional MIME-type keyed metadata
        execution_count: int | None = None, # Wire execution counter for the result
    ):
        self._send("execute_result", dict(data=data or {}, metadata=metadata or {}, execution_count=execution_count))

    def clear(self, wait: bool = False): self._send("clear_output", dict(wait=bool(wait)))
