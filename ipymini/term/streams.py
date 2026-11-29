"Stream buffering and coalescing for live emission or snapshot capture."
# - order: 3
# - title: Stream buffering

from itertools import groupby
from typing import Callable

__all__ = ["MiniStream", "coalesce_streams"]


class MiniStream:
    "File-like stream that line-buffers live output to a `sink` and optionally records chunks in `events`."

    def __init__(self,
        name: str, # Stream name, typically `'stdout'` or `'stderr'`
        events: list[dict] | None, # Mutable event list appended on write, or `None` when streaming live only
        sink: Callable[[str, str], None] | None = None, # Optional live callback `(name, text)` flushed on newline or `flush()`
    ):
        "Initialize stream buffer for `name` targeting `events` and/or `sink`."
        self.name = name
        self.events = events
        self.sink = sink
        self.buffer = []

    def write(self,
        value, # Text, bytes, or object coerced to string (empty or `None` is a no-op)
    ) -> int: # Number of characters written
        "Write `value` to the live line buffer and/or `events` list."
        if value is None: return 0
        if isinstance(value, bytes): text = value.decode(errors="replace")
        elif isinstance(value, str): text = value
        else: text = str(value)
        if not text: return 0
        if self.sink is not None: self._emit_live(text)
        if self.events is None: return len(text)
        self.events.append({"name": self.name, "text": text})
        return len(text)

    def writelines(self,
        lines, # Iterable of strings or values passed to `write`
    ) -> int: # Total characters written across all items
        "Write each item in `lines` sequentially."
        total = 0
        for line in lines: total += self.write(line) or 0
        return total

    def flush(self):
        "Flush any buffered text to `sink`."
        if self.sink is None or not self.buffer: return
        text, self.buffer = "".join(self.buffer), []
        self.sink(self.name, text)

    def isatty(self) -> bool: # Always `False`
        "Report that this captured stream is not a TTY."
        return False

    def _emit_live(self, text: str):
        self.buffer.append(text)
        if text.endswith("\n"): self.flush()


def coalesce_streams(
    events: list[dict], # Sequence of `{'name': ..., 'text': ...}` stream event dicts
) -> list[dict]: # Compacted list with adjacent same-name events joined
    """Merge adjacent same-name stream events into one event each.

    ```{python}
    ev = [{"name": "stdout", "text": "a"}, {"name": "stdout", "text": "b"}, {"name": "stderr", "text": "!"}]
    assert coalesce_streams(ev) == [{"name": "stdout", "text": "ab"}, {"name": "stderr", "text": "!"}]
    ```
    """
    return [dict(name=name, text="".join(e["text"] for e in grp)) for name, grp in groupby(events, key=lambda e: e["name"])]
