"""`ipycore.InteractiveShell` adapter for Jupyter execute, complete, inspect, history, comm, and debug requests.

One shared `ZMQInteractiveShell` serves the primary session and every subshell; each `MiniShell` adapter owns its session's wire `execution_count`, `last_execution_result`, and `is_primary` flag, while `ipycore` isolates per-execution state in a single `ContextVar`. Set `KERNMINI_DEBUG=1` to log shell debug lines to stderr.
"""
# - order: 1
# - title: MiniShell

import asyncio, os, sys, traceback
from contextlib import contextmanager, nullcontext
from importlib.metadata import PackageNotFoundError, version
from typing import Callable

# Ensure debugpy avoids sys.monitoring mode, which can stall kernel threads.
os.environ.setdefault("PYDEVD_USE_SYS_MONITORING", "0")

import ipycore, jety
from ipycore import InteractiveShell, install_io, use_sink
from kernmini import user_code

from ..debug import Debugger
from ..debug.cells import debug_cell_filename
from ..term import LiveSink, MiniDisplayFormatter
from .comms import get_comm_manager, set_kernel
from .ops import ops, run_op

__all__ = ["ZMQInteractiveShell", "MiniShell", "make_shell_factory"]

_debug = os.environ.get("KERNMINI_DEBUG", "").lower() in ("1", "true", "yes")
_real_stderr = sys.__stderr__
experimental_completions_key = "_jupyter_types_experimental"


def _dbg(*args):
    if _debug: print("[shell]", *args, file=_real_stderr, flush=True)


def _param_json(p) -> dict:
    d = {"label": p.label}
    if p.documentation: d["documentation"] = {"value": p.documentation}
    return d


def _sig_json(s) -> dict:
    d = {"label": s.label, "parameters": [_param_json(p) for p in s.parameters]}
    if s.documentation: d["documentation"] = {"value": s.documentation}
    return d


class ZMQInteractiveShell(InteractiveShell):
    "Kernel-wide `ipycore.InteractiveShell` named `ZMQInteractiveShell` for notebook environment detection."

    display_formatter_class = MiniDisplayFormatter
    emit_cell_errors = False

    def __init__(self, *, user_ns: dict | None = None, user_module=None):
        super().__init__(user_ns=user_ns, user_module=user_module)
        self.compile.get_code_name = lambda raw_code, transformed_code, number: debug_cell_filename(raw_code)
        self.kernel = None
        self._stream_sender = None
        self._display_sender = None
        self._input_sender = None

    def user_code(self): return user_code()

    def guard_ast(self, code_ast):
        if not code_ast.body or self.kernel is None: return nullcontext()
        if not (self.kernel.get_parent() or {}).get("metadata", {}).get("guarded"): return nullcontext()
        guard = getattr(self, "exec_guard", None)
        return guard(code_ast) if guard is not None else nullcontext()


class MiniShell:
    "Thin per-session adapter around the kernel's shared `ZMQInteractiveShell`, `Debugger`, and `CommManager`."

    def __init__(self,
        shell: ZMQInteractiveShell, # Kernel's shared `ZMQInteractiveShell`
        debugger: Debugger, # Kernel's shared DAP `Debugger`
        *,
        is_primary: bool = True, # True for the primary session owning kernel-wide wiring and teardown
    ):
        self.ipy = shell
        self.debugger = debugger
        self.is_primary = is_primary
        self.execution_count = 1
        self.last_execution_result = None
        if is_primary: self.ipy._default_session = self

    @contextmanager
    def execution_context(self, *,
        allow_stdin: bool, # Allow stdin prompts during execution
        silent: bool, # Suppress live stream and display emission
    ):
        "Bind a per-execution `LiveSink` for stdout, stderr, stdin, displays, and results."
        with use_sink(LiveSink(self.ipy, silent=silent, allow_stdin=allow_stdin)): yield

    @contextmanager
    def output_context(self, *, allow_stdin: bool = False):
        "Bind session state and a `LiveSink` for out-of-cell handlers such as comm callbacks."
        with self.ipy.execution_context(session=self), use_sink(LiveSink(self.ipy, silent=False, allow_stdin=allow_stdin)): yield

    def _exc_to_error(self, exc: BaseException) -> dict:
        tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
        return dict(ename=type(exc).__name__, evalue=str(exc), traceback=tb)

    def _op(self):
        "The operation in this execute's metadata, as `(name, params)`, or None for ordinary code."
        kernel = self.ipy.kernel
        md = kernel.get_parent().get("metadata", {}) if kernel else {}
        return next(((k, md[k]) for k in ops if k in md), None)

    async def _run_op(self, name, params):
        "Run operation `name`, publishing its result as this execute's `execute_result`."
        if (res := await run_op(self.ipy, name, params)) is None: return
        self.ipy.publish_result(*res)

    async def execute(self,
        code: str, # Python or notebook-syntax cell source to execute
        silent: bool = False, # Suppress live output and history when True
        store_history: bool = True, # Record cell in history when True
        user_expressions: dict | None = None, # Optional dict of expressions evaluated after execution
        allow_stdin: bool = False, # Allow `input()` and `getpass()` prompts during execution
        execution_count: int | None = None, # Wire execution counter supplied by `kernmini`
    ) -> dict: # Execute reply fields (`error`, `user_expressions`, `payload`)
        "Execute `code` (or a metadata kernel operation) and return errors, `user_expressions`, and `payload`."
        _dbg(f"execute start: {code[:30]!r}...")
        result, raised, user_expr = None, None, {}
        with self.ipy.execution_context(session=self, execution_count=execution_count):
            try:
                self.debugger.trace_current_thread()
                if op := self._op(): await self._run_op(*op)
                else: result = await self.ipy.run_cell_async(code, store_history=store_history, silent=silent)
                if (result is None or result.error is None) and user_expressions: user_expr = self.ipy.user_expressions(user_expressions)
            # Propagate task cancellation to kernmini; convert all other BaseExceptions (incl. KeyboardInterrupt/SystemExit) to error replies.
            except asyncio.CancelledError: raise
            except BaseException as exc:
                _dbg(f"execute: exception {type(exc).__name__}: {exc}")
                raised = exc
            payload = list(self.ipy.payload_manager.read_payload())

        if raised is not None: return dict(error=self._exc_to_error(raised), user_expressions={}, payload=payload)
        err = None if result is None else result.error
        error = dict(ename=type(err).__name__, evalue=str(err), traceback=result.traceback or []) if err is not None else None
        return dict(error=error, user_expressions=user_expr, payload=payload)

    def kernel_info(self) -> dict: # `kernel_info_reply` fields (`implementation`, `supported_features`, `language_info`)
        "Return `ipymini`'s contribution to `kernel_info_reply`."
        try: impl_version = version("ipymini")
        except PackageNotFoundError: impl_version = "0.0.0+local"
        pyver = ".".join(str(x) for x in sys.version_info[:3])
        return dict(implementation="ipymini", implementation_version=impl_version, banner="ipymini", supported_features=list(ops),
            language_info=dict(name="python", version=pyver, mimetype="text/x-python", file_extension=".py",
                pygments_lexer="python", codemirror_mode={"name": "ipython", "version": 3}, nbconvert_exporter="python"))

    def bind_kernel(self, kernel):
        "Attach `kernel` on the primary session so `get_ipython().kernel`, `execute_result`, and comms route through it."
        if not self.is_primary and self.ipy.kernel is not None: return
        self.ipy.kernel = kernel
        set_kernel(kernel)

    @property
    def comm_manager(self): return get_comm_manager()

    def comm_info(self, target_name: str | None = None) -> dict:
        "List open comms as `{'status': 'ok', 'comms': ...}`, optionally filtered by `target_name`."
        comms = {cid: {"target_name": comm.target_name} for cid, comm in self.comm_manager.comms.items()
            if target_name is None or comm.target_name == target_name}
        return {"status": "ok", "comms": comms}

    def message(self,
        msg_type: str, # Comm message type (`'comm_open'`, `'comm_msg'`, `'comm_close'`)
        content: dict, # Jupyter message content payload
        buffers: list, # Binary buffer frames accompanying the comm message
    ):
        "Dispatch an incoming comm message to `self.comm_manager`."
        msg = dict(header=dict(msg_type=msg_type), content=content, buffers=buffers)
        getattr(self.comm_manager, msg_type)(None, None, msg)

    def set_stream_sender(self, sender: Callable[[str, str], None] | None):
        "Set live stdout/stderr callback `(stream_name, text)` on the shared shell."
        if self.is_primary or self.ipy._stream_sender is None: self.ipy._stream_sender = sender

    def set_display_sender(self, sender: Callable[[dict], None] | None):
        "Set live display callback receiving event dicts on the shared shell."
        if self.is_primary or self.ipy._display_sender is None: self.ipy._display_sender = sender

    def set_input_sender(self, sender: Callable[[str, bool], str]):
        "Set the stdin input callback `(prompt, password) -> text` on the shared shell."
        if self.is_primary or self.ipy._input_sender is None: self.ipy._input_sender = sender

    async def complete(self, code: str, cursor_pos: int | None = None) -> dict:
        "Return a Jupyter `complete_reply` dict via `ipycore` (magics, paths, and `jety`), preserving spans and experimental metadata."
        pos = len(code) if cursor_pos is None else cursor_pos
        completions = await self.ipy.acomplete(code, pos)
        start, end = (completions[0].start, completions[0].end) if completions else (pos, pos)
        exp = [dict(start=c.start, end=c.end, text=c.text, type=c.type, signature=c.signature) for c in completions]
        return dict(matches=[c.text for c in completions], cursor_start=start, cursor_end=end,
            metadata={experimental_completions_key: exp}, status="ok")

    async def inspect(self,
        code: str, # Source buffer containing the expression to inspect
        cursor_pos: int | None = None, # Cursor offset in `code` (defaults to end of string)
        detail_level: int = 0, # Detail level (`0` for brief, `1` for full source)
    ) -> dict: # Jupyter `inspect_reply` dict with `status`, `found`, `data`, and `metadata`
        "Return `text/plain` help and Monaco camelCase `application/json` signature help via `ipycore` and `jety`."
        info = await self.ipy.ainspect(code, cursor_pos, detail_level)
        bundle = {}
        if info.text: bundle["text/plain"] = info.text
        if info.signatures:
            sigs = [_sig_json(s) for s in info.signatures]
            sig_help = dict(signatures=sigs, activeSignature=info.active_signature)
            if info.active_parameter is not None: sig_help["activeParameter"] = info.active_parameter
            bundle["application/json"] = sig_help
            bundle.setdefault("text/plain", "\n".join(s["label"] for s in sigs))
        return dict(status="ok", found=bool(bundle), data=bundle, metadata={})

    def is_complete(self, code: str) -> dict:
        "Report whether `code` is syntactically complete as `{'status': ...}` plus `'indent'` when incomplete."
        status, indent_spaces = self.ipy.check_complete(code)
        reply = {"status": status}
        if status == "incomplete": reply["indent"] = " " * indent_spaces
        return reply

    def history(self,
        hist_access_type: str, # Query mode: `'tail'`, `'range'`, or `'search'`
        output: bool, # Include execution output in returned tuples
        raw: bool, # Return raw untransformed input when True
        session: int = 0, # Session number for `'range'` queries
        start: int = 0, # Starting line number for `'range'` queries
        stop: int | None = None, # Exclusive stop line number for `'range'` queries
        n: int | None = None, # Maximum entries for `'tail'` or `'search'` queries
        pattern: str | None = None, # Glob pattern for `'search'` queries
        unique: bool = False, # Deduplicate results for `'search'` queries
    ) -> dict: # Jupyter `history_reply` dict with `status` and `history`
        "Return in-memory shell history entries matching `hist_access_type`."
        hm = self.ipy.history_manager
        if hist_access_type == "tail": hist = hm.get_tail(n, raw=raw, output=output, include_latest=True)
        elif hist_access_type == "range": hist = hm.get_range(session, start, stop, raw=raw, output=output)
        elif hist_access_type == "search": hist = hm.search(pattern, raw=raw, output=output, n=n, unique=unique)
        else: hist = []
        return {"status": "ok", "history": list(hist)}

    def debug_request(self, request: dict) -> dict:
        "Handle a Jupyter `debug_request` DAP message via `self.debugger`, returning `{'response': ..., 'events': ...}`."
        response, events = self.debugger.process_request(request)
        return {"response": response, "events": events}

    def set_env(self, env: dict[str, str | None]):
        "Update process environment variables in `os.environ` (`None` unsets a key)."
        for k, v in env.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

    def shutdown(self):
        "Shut down kernel-wide resources such as `jety`'s `ty` server on primary session teardown only."
        if self.is_primary: jety.shutdown()


def make_shell_factory(*, user_ns: dict | None = None) -> Callable[[], MiniShell]:
    "Return a `kernmini` session factory backed by one shared `ZMQInteractiveShell` and per-session `MiniShell` adapters."
    shared = None

    def shell_factory() -> MiniShell:
        nonlocal shared
        if shared is None:
            shell = ZMQInteractiveShell(user_ns=user_ns).install()
            os.environ.setdefault("MPLBACKEND", ipycore.inline_backend_url())
            install_io(allow_stdin=False)
            kernel_modules = [m.__file__ for m in sys.modules.values() if getattr(m, "__file__", None)]
            shared = shell, Debugger(shell, kernel_modules=kernel_modules)
            return MiniShell(*shared, is_primary=True)
        return MiniShell(*shared, is_primary=False)

    return shell_factory
