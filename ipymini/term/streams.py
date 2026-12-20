"Line-buffered live stream adapter for kernel stdout and stderr."
# - order: 2
# - title: Stream buffering

import threading
from typing import Callable

__all__ = ["LineBuffer", "MiniStream"]


class LineBuffer:
    "Thread-safe line buffer shared across stdout and stderr so stream switches flush pending text in order."

    def __init__(self,
        sink: Callable[[str, str], None], # Live callback `(name, text)` invoked on flush
    ):
        self.sink, self.name, self.chunks, self._lock = sink, None, [], threading.Lock()

    def write(self, name: str, text: str):
        "Buffer `text` for `name`, flushing any prior stream first and flushing immediately on a trailing newline."
        prev = curr = None
        with self._lock:
            if self.chunks and self.name != name: prev, self.chunks = (self.name, "".join(self.chunks)), []
            self.name = name
            self.chunks.append(text)
            if text.endswith("\n"): curr, self.chunks = (name, "".join(self.chunks)), []
        if prev is not None: self.sink(*prev)
        if curr is not None: self.sink(*curr)

    def flush(self):
        "Flush any buffered text to `sink`."
        with self._lock:
            if not self.chunks: return
            name, text, self.chunks = self.name, "".join(self.chunks), []
        self.sink(name, text)


class MiniStream:
    "File-like stream that line-buffers live output to a kernel `sink`."

    def __init__(self,
        name: str, # Stream name, typically `'stdout'` or `'stderr'`
        sink: Callable[[str, str], None] | LineBuffer, # Live callback `(name, text)` or shared `LineBuffer`
    ):
        "Initialize a line-buffered stream for `name` targeting `sink`."
        self.name = name
        self.buffer = sink if isinstance(sink, LineBuffer) else LineBuffer(sink)

    def write(self, value) -> int:
        "Write `value` (text, bytes, or coerced via `str`; `None` or empty is a no-op) to the live line buffer, returning character count."
        if value is None: return 0
        text = value.decode(errors="replace") if isinstance(value, bytes) else value if isinstance(value, str) else str(value)
        if not text: return 0
        self.buffer.write(self.name, text)
        return len(text)

    def writelines(self, lines) -> int:
        "Write each item in `lines` sequentially."
        return sum(self.write(line) or 0 for line in lines)

    def flush(self):
        "Flush any buffered text to `sink`."
        self.buffer.flush()

    def isatty(self) -> bool: return False
