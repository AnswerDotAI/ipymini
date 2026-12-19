"""Live IO sink and metadata-aware display formatter for `ipymini`.

`MiniDisplayFormatter` preserves `full=True` display metadata via `full_metadata` and merges MRO-matched `type_metadata` entries (such as `text/html.prose` registered by Rustygate) without monkeypatching `ipycore`. `LiveSink` routes `ipycore`'s ContextVar stdout, stderr, stdin, display, result, and clear events live through `kernmini`.
"""
# - order: 1
# - title: Live IO sink and display formatter

import logging

from ipycore.formatters import DisplayFormatter
from ipycore.io import IOSink

from .streams import MiniStream

__all__ = ["MiniDisplayFormatter", "LiveSink", "full_metadata", "type_metadata"]

log = logging.getLogger("ipymini.term")


def full_metadata(obj, metadata: dict) -> dict:
    "Attach `'full': True` to `metadata` when `obj.full is True`."
    return {**metadata, "full": True} if getattr(obj, "full", False) is True else metadata


type_metadata = {}


def _apply_type_metadata(obj, data: dict, metadata: dict) -> dict:
    if not type_metadata: return metadata
    merged = None
    for cls in reversed(type(obj).__mro__):
        extra = type_metadata.get(f"{cls.__module__}.{cls.__qualname__}")
        if not extra: continue
        for mime, md in extra.items():
            if mime not in data: continue
            if merged is None: merged = dict(metadata)
            merged[mime] = {**(merged.get(mime) or {}), **md}
    return metadata if merged is None else merged


class MiniDisplayFormatter(DisplayFormatter):
    "`DisplayFormatter` subclass attaching `full` metadata and MRO-merged `type_metadata`."

    def format(self, obj, include=None, exclude=None):
        data, meta = super().format(obj, include=include, exclude=exclude)
        return data, _apply_type_metadata(obj, data, full_metadata(obj, meta))


class LiveSink(IOSink):
    "Per-execution live `IOSink` streaming stdout, stderr, stdin, displays, and results to `kernmini`."

    handles_display = True

    def __init__(self,
        shell, # Owning `ZMQInteractiveShell` supplying live stream, display, input, and kernel IOPub senders
        *,
        silent: bool = False, # Suppress live stream, display, and result emission
        allow_stdin: bool = False, # Allow `input()` and `getpass()` prompts via the kernel input sender
    ):
        self.shell = shell
        self.silent = bool(silent)
        stream_sink = None if self.silent else shell._stream_sender
        self.stdout = None if stream_sink is None else MiniStream("stdout", stream_sink)
        self.stderr = None if stream_sink is None else MiniStream("stderr", stream_sink)
        self.stdin = self._read_stdin if (allow_stdin and shell._input_sender is not None) else None

    def _read_stdin(self, prompt: str = "", password: bool = False) -> str:
        self.flush()
        return self.shell._input_sender(prompt, password)

    def flush(self):
        "Flush buffered live stdout and stderr streams, logging any delivery error."
        for stream in (self.stdout, self.stderr):
            if stream is None: continue
            try: stream.flush()
            except Exception: log.warning("failed flushing streams", exc_info=True)

    def display(self,
        data: dict, # MIME-type keyed display bundle
        metadata: dict | None = None, # Optional MIME-type keyed metadata
        transient: dict | None = None, # Optional transient display fields such as `display_id`
        update: bool = False, # True to emit an `update_display_data` event instead of `display_data`
        buffers=None, # Optional binary buffer frames
    ):
        if self.silent or self.shell._display_sender is None: return
        self.flush()
        self.shell._display_sender(dict(type="display", data=data, metadata=metadata or {},
            transient=transient or {}, update=bool(update), buffers=buffers))

    def result(self,
        data: dict, # MIME-type keyed result bundle
        metadata: dict | None = None, # Optional MIME-type keyed metadata
        execution_count: int | None = None, # Wire execution counter for the result
    ):
        if self.silent or self.shell.kernel is None: return
        self.flush()
        self.shell.kernel.iopub.send("execute_result",
            content=dict(data=data, metadata=metadata or {}, execution_count=execution_count))

    def clear(self, wait: bool = False):
        if self.silent or self.shell._display_sender is None: return
        self.flush()
        self.shell._display_sender({"type": "clear_output", "wait": bool(wait)})
