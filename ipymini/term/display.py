"""Display publisher, displayhook, and IPython display patches for ipymini.

Importing this module applies three IPython `@patch` overrides used by `ipymini`, `dialoghelper`, and `clikernel`:

- `DisplayFormatter.format`: preserves `full=True` display metadata via `full_metadata` and merges configured MRO `type_metadata`.
- `DisplayObject.__repr__`: formats a compact type-and-value summary instead of `<DisplayObject object>`.
- `TextDisplayObject.__init__`: accepts `PurePath` values and avoids IPython's implicit URL or file fetching for string `data`.
"""
# - order: 1
# - title: Display publisher and patches

import contextvars, sys

from pathlib import PurePath
from IPython.core.displayhook import DisplayHook
from IPython.core.displaypub import DisplayPublisher
from IPython.core.formatters import DisplayFormatter
from IPython.display import DisplayObject, TextDisplayObject
from fastcore.basics import patch
from fastcore.xtras import truncstr

__all__ = ["MiniDisplayPublisher", "MiniDisplayHook", "full_metadata", "type_metadata"]


class MiniDisplayPublisher(DisplayPublisher):
    "IPython `DisplayPublisher` that streams display events live or buffers them for snapshots."

    def __init__(self,
        sender=None, # Optional callable receiving each display or `clear_output` event dict when live
        live_var=None, # Optional `ContextVar[bool]` toggling live emission vs buffering
    ):
        "Initialize display publisher with optional live `sender` and `live_var` gate."
        super().__init__()
        self.events = []
        self.sender = sender
        self.live_var = live_var

    def set_sender(self, sender):
        "Set the live display event sender callable, or `None` to buffer events."
        self.sender = sender

    def publish(self,
        data: dict, # MIME-type keyed display bundle
        metadata: dict | None = None, # Optional MIME-type keyed metadata
        transient: dict | None = None, # Optional transient display fields such as `display_id`
        update: bool = False, # True to emit an `update_display_data` event instead of `display_data`
        **kwargs,
    ):
        "Emit a display event live when active, or append it to `self.events`."
        buffers = kwargs.get("buffers")
        event = dict(type="display", data=data, metadata=metadata or {}, transient=transient or {}, update=bool(update), buffers=buffers)
        live = self.live_var.get() if self.live_var is not None else False
        if self.sender is not None and live: self.sender(event)
        else: self.events.append(event)

    def clear_output(self, wait: bool = False):
        "Emit a `clear_output` event live when active (`wait=True` waits for new output before clearing), or append it to `self.events`."
        event = {"type": "clear_output", "wait": bool(wait)}
        live = self.live_var.get() if self.live_var is not None else False
        if self.sender is not None and live: self.sender(event)
        else: self.events.append(event)


class MiniDisplayHook(DisplayHook):
    "IPython `DisplayHook` that publishes each result when bound to a kernel and retains the last result in ContextVars."

    sender = None

    # ContextVars so concurrent callbacks cannot read or clobber an execution's result
    _last = contextvars.ContextVar("ipymini.dh_last", default=None)
    _last_metadata = contextvars.ContextVar("ipymini.dh_last_metadata", default=None)
    _last_execution_count = contextvars.ContextVar("ipymini.dh_last_execution_count", default=None)

    @property
    def last(self): return self._last.get()
    @last.setter
    def last(self, v): self._last.set(v)

    @property
    def last_metadata(self): return self._last_metadata.get()
    @last_metadata.setter
    def last_metadata(self, v): self._last_metadata.set(v)

    @property
    def last_execution_count(self): return self._last_execution_count.get()
    @last_execution_count.setter
    def last_execution_count(self, v): self._last_execution_count.set(v)

    def write_output_prompt(self):
        "Record the active execution count before formatting output."
        self.last_execution_count = self.exec_result.execution_count if self.exec_result is not None else self.prompt_count

    def write_format_data(self, format_dict: dict, md_dict: dict | None = None):
        "Store formatted output in ContextVars and emit `execute_result` when `sender` is bound."
        self.last = format_dict
        self.last_metadata = md_dict or {}
        if self.sender is not None:
            sys.stdout.flush()
            sys.stderr.flush()
            self.sender("execute_result", content=dict(data=format_dict, metadata=self.last_metadata, execution_count=self.last_execution_count))

    def finish_displayhook(self): self._is_active = False


def full_metadata(obj, metadata: dict) -> dict:
    "Attach `'full': True` to `metadata` when `obj` has a truthy `full` attribute."
    return {**metadata, "full": True} if getattr(obj, "full", False) else metadata


type_metadata: dict[str, dict[str, dict]] = {}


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


_previous_format = getattr(DisplayFormatter.format, "_ipymini_prev", DisplayFormatter.format)

@patch
def format(self:DisplayFormatter, obj, include=None, exclude=None):
    data,meta = _previous_format(self, obj, include=include, exclude=exclude)
    return data, _apply_type_metadata(obj, data, full_metadata(obj, meta))
DisplayFormatter.format._ipymini_prev = _previous_format

@patch
def __repr__(self:DisplayObject):
    s = self.data or self.url or self.filename
    if s is None: return object.__repr__(self)
    return f"{type(self).__name__}({s if isinstance(s, str) else truncstr(str(s), 30)})"

# IPython's `DisplayObject.__init__` fetches `data` as a URL when it starts with `http`, and loads it as a file when one of that name exists
@patch
def __init__(self:TextDisplayObject, data=None, url=None, filename=None, metadata=None):
    if isinstance(data, PurePath): data = str(data)
    self.url,self.filename,self.data = url,filename,data
    if metadata is not None: self.metadata = metadata
    elif self.metadata is None: self.metadata = {}
    self.reload()
    self._check_data()
