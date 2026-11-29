"Capture IPython streams, display events, execution results, and payloads per execution."
# - order: 2
# - title: Output capture

import contextvars, logging
from contextlib import contextmanager
from typing import Callable

from .display import MiniDisplayHook, MiniDisplayPublisher
from .io import thread_local_io
from .streams import MiniStream, coalesce_streams

__all__ = ["IPythonCapture"]

log = logging.getLogger("ipymini.term")


class IPythonCapture:
    "Coordinate `MiniDisplayPublisher`, `MiniDisplayHook`, and `MiniStream` capture for an IPython shell."

    def __init__(self,
        shell, # IPython `InteractiveShell` instance whose display hooks are replaced
        request_input: Callable[[str, bool], str], # Callback `(prompt, password) -> text` for stdin requests
    ):
        "Install display and stream capture hooks on `shell`."
        self.shell = shell
        self.request_input = request_input
        self.display_sender = None
        self.display_live = contextvars.ContextVar("ipymini.display_live", default=False)
        self.shell.display_pub = MiniDisplayPublisher(self.display_sender, self.display_live)
        self.shell.displayhook = MiniDisplayHook(shell=self.shell)
        self.shell.display_trap.hook = self.shell.displayhook

        self.stream_events = []
        self.stream_sender = None
        self.stream_live = contextvars.ContextVar("ipymini.stream_live", default=False)
        self.stdout = MiniStream("stdout", self.stream_events, sink=self._emit_stream)
        self.stderr = MiniStream("stderr", self.stream_events, sink=self._emit_stream)

    def set_stream_sender(self,
        sender: Callable[[str, str], None] | None, # Callback `(stream_name, text)` for live output, or `None` to buffer
    ):
        "Set or clear the live stdout/stderr sender."
        self.stream_sender = sender
        ev = None if sender is not None else self.stream_events
        self.stdout.events, self.stderr.events = ev, ev

    def set_display_sender(self,
        sender: Callable[[dict], None] | None, # Callback receiving display event dicts live, or `None` to buffer
    ):
        "Set or clear the live display event sender."
        self.display_sender = sender
        if hasattr(self.shell.display_pub, "set_sender"): self.shell.display_pub.set_sender(sender)

    def set_input_sender(self,
        sender: Callable[[str, bool], str], # Callback `(prompt, password) -> text` for stdin requests
    ):
        "Replace the stdin input callback."
        self.request_input = sender

    def reset(self):
        "Clear buffered display events, last result state, traceback, and stream events."
        self.shell.display_pub.events.clear()
        self.shell.displayhook.last = None
        self.shell.displayhook.last_metadata = None
        self.shell.displayhook.last_execution_count = None
        self.shell._last_traceback = None
        self.stream_events.clear()

    @contextmanager
    def capture(self, *,
        allow_stdin: bool, # Allow `input()` and `getpass()` via `request_input`
        silent: bool, # Suppress live stream and display emission while capturing
    ):
        "Context manager routing thread-local IO to captured streams and flushing on exit."
        display_token = self.display_live.set(not silent and self.display_sender is not None)
        stream_token = self.stream_live.set(not silent and self.stream_sender is not None)
        try:
            with thread_local_io(self.shell, self.stdout, self.stderr, self.request_input, allow_stdin): yield
        finally:
            try:
                self.stdout.flush()
                self.stderr.flush()
            except Exception: log.warning("failed flushing captured streams", exc_info=True)
            self.stream_live.reset(stream_token)
            self.display_live.reset(display_token)

    def consume_payload(self) -> list[dict]: # Deduplicated payload entries from the shell's `payload_manager`
        "Read and clear IPython's payload list, keeping only the newest `set_next_input` entry."
        payload = self.shell.payload_manager.read_payload()
        self.shell.payload_manager.clear_payload()
        return self._dedupe_set_next_input(payload)

    def snapshot(self, *,
        result=None, # Optional override for the formatted result MIME bundle
        result_metadata=None, # Optional override for the result metadata dict
    ) -> dict: # Dict with `streams`, `display`, `result`, and `result_metadata`
        "Collect buffered streams, display events, and execution result into a reply snapshot."
        streams = [] if self.stream_sender is not None else coalesce_streams(self.stream_events)
        display_events = [] if self.display_sender is not None else list(self.shell.display_pub.events)
        if result is None: result = self.shell.displayhook.last
        if result_metadata is None: result_metadata = self.shell.displayhook.last_metadata or {}
        if self.shell.displayhook.sender is not None: result = None
        return dict(streams=streams, display=display_events, result=result, result_metadata=result_metadata)

    def _emit_stream(self, name: str, text: str):
        if self.stream_live.get() and self.stream_sender is not None and text: self.stream_sender(name, text)

    def _dedupe_set_next_input(self, payload: list[dict]) -> list[dict]:
        "Deduplicate set_next_input payloads, keeping the newest."
        if not payload: return payload
        seen = False
        deduped = []
        for item in reversed(payload):
            if isinstance(item, dict) and item.get("source") == "set_next_input":
                if seen: continue
                seen = True
            deduped.append(item)
        return list(reversed(deduped))
