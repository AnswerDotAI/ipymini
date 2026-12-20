"""`ipycore.Shell` adapter for Jupyter execute, complete, inspect, history, comm, and debug requests.

One shared `ZMQInteractiveShell` serves the primary session and every subshell; each `MiniShell` adapter holds its own `Session`, `kernel` handle, and `is_primary` flag, while `ipycore` isolates per-request and per-cell state in a `ContextVar`. Set `KERNMINI_DEBUG=1` to log shell debug lines to stderr.
"""
# - order: 1
# - title: MiniShell

import asyncio, os, sys
from contextlib import contextmanager, nullcontext
from importlib.metadata import PackageNotFoundError, version
from typing import Callable

# Ensure debugpy avoids sys.monitoring mode, which can stall kernel threads.
os.environ.setdefault("PYDEVD_USE_SYS_MONITORING", "0")

import ipycore, jety
from ipycore import Shell, install_io
from kernmini import CommandGroup, user_code

from ..debug import Debugger
from ..debug.cells import debug_cell_filename
from ..term import LiveSink, full_metadata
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


class ZMQInteractiveShell(Shell):
    "Shared kernel shell named `ZMQInteractiveShell` for third-party notebook detection."


def _guard_ast(shell, code_ast):
    if not code_ast.body or not shell.kernel.current_metadata().get("guarded"): return nullcontext()
    guard = getattr(shell, "exec_guard", None)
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
        self.session = shell.default_session if is_primary else shell.new_session()
        self.debugger = debugger
        self.is_primary = is_primary
        self.kernel = None

    @contextmanager
    def output_context(self, *, allow_stdin: bool = False):
        "Bind session state and a `LiveSink` for out-of-cell handlers such as comm callbacks."
        with self.session.bind(LiveSink(self.kernel, silent=False, allow_stdin=allow_stdin)): yield

    def _op(self):
        "The operation in this execute's metadata, as `(name, params)`, or None for ordinary code."
        md = self.kernel.current_metadata()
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
        if _debug: _dbg(f"execute start: {code[:30]!r}...")
        res, raised, user_expr, error = None, None, {}, None
        sink = LiveSink(self.kernel, silent=silent, allow_stdin=allow_stdin)
        with self.session.bind(sink, count=execution_count) as ctx:
            try:
                self.debugger.trace_current_thread()
                if op := self._op(): await self._run_op(*op)
                else: res = await self.ipy.arun(code, store_history=store_history, silent=silent)
                if (res is None or res.error is None) and user_expressions: user_expr = self.ipy.user_expressions(user_expressions)
            # Propagate task cancellation to kernmini; convert all other BaseExceptions (incl. KeyboardInterrupt/SystemExit) to error replies.
            except asyncio.CancelledError: raise
            except BaseException as exc: raised = exc
            if raised is not None or (res is not None and res.error is not None):
                if raised is None and res.evalue is not None and res.traceback is not None:
                    error = dict(ename=type(res.error).__name__, evalue=res.evalue, traceback=res.traceback)
                else:
                    try: error = self.ipy.format_error(raised if raised is not None else res.error)
                    except KeyboardInterrupt as ki: error = self.ipy.format_error(ki, chain=False)
            if _debug and error is not None: _dbg(f"execute: error {error['ename']}: {error['evalue']}")
            payload = list(ctx.payloads)

        return dict(error=error, user_expressions={} if raised is not None else user_expr, payload=payload)

    def kernel_info(self) -> dict: # `kernel_info_reply` fields (`implementation`, `supported_features`, `language_info`)
        "Return `ipymini`'s contribution to `kernel_info_reply`."
        try: impl_version = version("ipymini")
        except PackageNotFoundError: impl_version = "0.0.0+local"
        pyver = ".".join(str(x) for x in sys.version_info[:3])
        return dict(implementation="ipymini", implementation_version=impl_version, banner="ipymini", supported_features=list(ops),
            language_info=dict(name="python", version=pyver, mimetype="text/x-python", file_extension=".py",
                pygments_lexer="python", codemirror_mode={"name": "ipython", "version": 3}, nbconvert_exporter="python"))

    def bind_kernel(self, kernel):
        "Attach `kernel` to this session, and bind the primary kernel for `get_ipython().kernel` and comms."
        self.kernel = kernel
        if self.is_primary:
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
        if hist_access_type not in ("tail", "range", "search"): return {"status": "ok", "history": []}
        hist = self.ipy.history(hist_access_type, output=output, raw=raw, session=session, start=start, stop=stop,
            n=n, pattern=pattern, unique=unique, include_latest=True)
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
        "Close session-owned Matplotlib figures and shut down `jety` on primary session teardown."
        self.session.close()
        if self.is_primary: jety.shutdown()


def make_shell_factory(*, user_ns: dict | None = None) -> Callable[[], MiniShell]:
    "Return a `kernmini` session factory backed by one shared `ZMQInteractiveShell` and per-session `MiniShell` adapters."
    shared = None

    def shell_factory() -> MiniShell:
        nonlocal shared
        if shared is None:
            shell = ZMQInteractiveShell(ns=user_ns, emit_errors=False, user_code=user_code, guard_ast=_guard_ast,
                code_name=lambda raw, *_: debug_cell_filename(raw), wrap_command=lambda proc: CommandGroup(proc.pid)).install()
            shell.register_metadata(object, full_metadata)
            os.environ.setdefault("MPLBACKEND", ipycore.inline_backend_url())
            install_io(allow_stdin=False)
            kernel_modules = [m.__file__ for m in sys.modules.values() if getattr(m, "__file__", None)]
            shared = shell, Debugger(shell, kernel_modules=kernel_modules)
            return MiniShell(*shared, is_primary=True)
        return MiniShell(*shared, is_primary=False)

    return shell_factory
