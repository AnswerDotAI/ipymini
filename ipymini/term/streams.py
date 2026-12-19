"Line-buffered live stream adapter for kernel stdout and stderr."
# - order: 2
# - title: Stream buffering

import threading
from typing import Callable

__all__ = ["MiniStream"]


class MiniStream:
    "File-like stream that line-buffers live output to a kernel `sink`."

    def __init__(self,
        name: str, # Stream name, typically `'stdout'` or `'stderr'`
        sink: Callable[[str, str], None], # Live callback `(name, text)` flushed on newline or `flush()`
    ):
        "Initialize a line-buffered stream for `name` targeting `sink`."
        self.name = name
        self.sink = sink
        self.buffer = []
        self._lock = threading.Lock()

    def write(self, value) -> int:
        "Write `value` (text, bytes, or coerced via `str`; `None` or empty is a no-op) to the live line buffer, returning character count."
        if value is None: return 0
        if isinstance(value, bytes): text = value.decode(errors="replace")
        elif isinstance(value, str): text = value
        else: text = str(value)
        if not text: return 0
        flush_text = None
        with self._lock:
            self.buffer.append(text)
            if text.endswith("\n"): flush_text, self.buffer = "".join(self.buffer), []
        if flush_text: self.sink(self.name, flush_text)
        return len(text)

    def writelines(self, lines) -> int:
        "Write each item in `lines` sequentially."
        total = 0
        for line in lines: total += self.write(line) or 0
        return total

    def flush(self):
        "Flush any buffered text to `sink`."
        with self._lock:
            if not self.buffer: return
            text, self.buffer = "".join(self.buffer), []
        self.sink(self.name, text)

    def isatty(self) -> bool: return False
