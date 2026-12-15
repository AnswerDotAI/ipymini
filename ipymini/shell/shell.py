"""IPython `InteractiveShell` adapter for Jupyter execute, complete, inspect, history, comm, and debug requests.

`MiniShell` wraps an IPython shell with `IPythonCapture`, `Debugger`, `ipymini.shell.ops`, and `ipymini.shell.comms`. `execute` catches `Exception` and `KeyboardInterrupt` into the returned `error` dict rather than raising, while process/task `BaseException` subclasses propagate. Set `IPYMINI_USE_JEDI=0/1` to override IPython's Jedi completer setting, or `KERNMINI_DEBUG=1` to log shell debug lines to stderr.
"""
# - order: 1
# - title: MiniShell

import ast, asyncio, json, logging, os, sys, threading, traceback, warnings
from importlib.metadata import PackageNotFoundError, version
from contextlib import contextmanager, nullcontext
from typing import Callable

# Ensure debugpy avoids sys.monitoring mode, which can stall kernel threads.
os.environ.setdefault("PYDEVD_USE_SYS_MONITORING", "0")

from fastcore.basics import str2bool
from fastcore.aio import enable_async_magics
from IPython.core.async_helpers import _asyncio_runner
from IPython.core.application import BaseIPythonApplication
from IPython.core.completer import ProvisionalCompleterWarning
from IPython.core.completer import rectify_completions as _rectify_completions
from IPython.core.interactiveshell import InteractiveShell
from IPython.core.shellapp import InteractiveShellApp
from IPython.utils.tokenutil import token_at_cursor
from kernmini import user_code


from ..debug.cells import debug_cell_filename
from ipymini.debug import Debugger
from .comms import get_comm_manager, set_kernel
from .ops import ops, run_op
from .sighelp import sig_help
from ipymini.term import IPythonCapture

__all__ = ["MiniShell"]

_debug = os.environ.get("KERNMINI_DEBUG", "").lower() in ("1", "true", "yes")
_real_stderr = sys.__stderr__  # Use original stderr, not wrapped version


def _dbg(*args):
    if _debug: print("[shell]", *args, file=_real_stderr, flush=True)


experimental_completions_key = "_jupyter_types_experimental"
log = logging.getLogger("ipymini.startup")
startup_done = False
startup_lock = threading.Lock()


def _rank(c, ns):
    "Sort key for completion `c`: parameters, then names defined in `__main__`, then the rest, with private names last in each group"
    r = 1 if c.type == "param" else 2 if getattr(ns.get(c.text), "__module__", None) == "__main__" else 3
    return r + 0.1 if c.text.startswith("_") else r


def _maybe_json(value):
    if isinstance(value, str):
        try: return json.loads(value)
        except json.JSONDecodeError: return {}
    return value


def _env_flag(name: str) -> bool | None:
    "Parse env var `name` to bool; return None if unset/invalid."
    raw = os.environ.get(name)
    if raw is None: return None
    try: return str2bool(raw)
    except TypeError: return None


class _MiniShellApp(BaseIPythonApplication, InteractiveShellApp):
    "Minimal IPython app for loading config/extensions/startup."

    name = "ipython-kernel"

    def __init__(self, shell, **kwargs):
        super().__init__(**kwargs)
        self.shell = shell

    def init_shell(self):
        if self.shell: self.shell.configurables.append(self)


def _init_ipython_app(shell):
    global startup_done
    with startup_lock:
        if startup_done: return
        app = _MiniShellApp(shell)
        app.init_profile_dir()
        app.init_config_files()
        app.load_config_file()
        if shell is not None: shell.update_config(app.config)
        app.init_path()
        app.init_shell()
        app.init_extensions()
        app.init_code()
        startup_done = True


def _share_history(shell, parent):
    "Point `shell`'s in-memory history at `parent`'s, then rebind `In`/`Out` in the shared user_ns (which `shell`'s init clobbered)."
    hm,phm = shell.history_manager,parent.history_manager
    hm.input_hist_parsed,hm.input_hist_raw = phm.input_hist_parsed,phm.input_hist_raw
    hm.output_hist,hm.output_hist_reprs,hm.dir_hist = phm.output_hist,phm.output_hist_reprs,phm.dir_hist
    shell.init_user_ns()


def _exec_guard(shell):
    kernel = getattr(shell, "kernel", None)
    if not (kernel and (kernel.get_parent() or {}).get("metadata", {}).get("guarded")): return None
    main = InteractiveShell.instance() if InteractiveShell.initialized() else shell
    return getattr(main, "exec_guard", None)


def _patch_all_interactivity(shell):
    "Make `ast_node_interactivity='all'` display top-level expressions only, keeping loops and blocks silent, and enter an optional guard on marked executes."
    if getattr(shell.run_ast_nodes, '_ipymini_all', False): return
    run = shell.run_ast_nodes
    async def run_ast_nodes(nodelist, cell_name, interactivity='last_expr', **kwargs):
        guard = _exec_guard(shell) if nodelist else None
        ctx = guard(ast.Module(body=nodelist, type_ignores=[])) if guard is not None else nullcontext()
        entered = False
        try:
            with ctx:
                entered = True
                if interactivity != 'all': return await run(nodelist, cell_name, interactivity, **kwargs)
                for n in nodelist:
                    if await run([n], cell_name, 'last' if isinstance(n, ast.Expr) else 'none', **kwargs): return True
                return False
        except PermissionError as e:
            if res := kwargs.get('result'): setattr(res, 'error_in_exec' if entered else 'error_before_exec', e)
            shell.showtraceback((type(e), e, None))
            return True
    run_ast_nodes._ipymini_all = True
    shell.run_ast_nodes = run_ast_nodes


class MiniShell:
    "IPython `InteractiveShell` adapter exposing async execution, completion, inspection, history, comms, and DAP debugging."

    def __init__(self,
        request_input: Callable[[str, bool], str], # Callback `(prompt, password) -> text` for stdin requests
        debug_event_callback: Callable[[dict], None] | None = None, # Optional callback receiving DAP event dicts live
        *,
        user_ns: dict | None = None, # Shared or custom namespace dict for IPython execution
        use_singleton: bool = True, # True to reuse `InteractiveShell.instance()`, False for an isolated subshell
    ):
        "Initialize IPython shell, IO capture, startup profile, and DAP debugger hooks."
        from IPython.core import page

        os.environ.setdefault("MPLBACKEND", "module://matplotlib_inline.backend_inline")
        if use_singleton: self.ipy = InteractiveShell.instance(user_ns=user_ns)
        else:
            self.ipy = InteractiveShell(user_ns=user_ns)
            if InteractiveShell.initialized() and user_ns is InteractiveShell.instance().user_ns:
                _share_history(self.ipy, InteractiveShell.instance())
        enable_async_magics(self.ipy)
        _patch_all_interactivity(self.ipy)
        use_jedi = _env_flag("IPYMINI_USE_JEDI")
        if use_jedi is not None: self.ipy.Completer.use_jedi = use_jedi
        # IPython's `provisionalcompleter()` swaps the process's warning filters. Completions on two subshell threads would race.
        warnings.filterwarnings("ignore", category=ProvisionalCompleterWarning)

        def _code_name(raw_code: str, transformed_code: str, number: int) -> str: return debug_cell_filename(raw_code)

        self.ipy.compile.get_code_name = _code_name
        self.request_input = request_input
        self.capture = IPythonCapture(self.ipy, request_input=request_input)

        self.ipy.set_hook("show_in_pager", page.as_hook(self._show_in_pager), 99)
        self.ipy._last_traceback = None

        def _showtraceback(etype, evalue, stb): self.ipy._last_traceback = stb

        def _enable_gui(gui=None): self.ipy.active_eventloop = gui

        def _set_next_input(text: str, replace: bool = False):
            payload = dict(source="set_next_input", text=text, replace=bool(replace))
            self.ipy.payload_manager.write_payload(payload)

        self.ipy._showtraceback = _showtraceback
        self.ipy.enable_gui = _enable_gui
        self.ipy.set_next_input = _set_next_input
        _init_ipython_app(self.ipy)
        kernel_modules = [module.__file__ for module in sys.modules.values() if getattr(module, "__file__", None)]
        self.debugger = Debugger(debug_event_callback, kernel_modules=kernel_modules,
            debug_just_my_code=False, filter_internal_frames=True)

    @contextmanager
    def execution_context(self, *,
        allow_stdin: bool, # Allow stdin prompts during execution
        silent: bool, # Suppress live stream and display emission
    ):
        "Reset capture buffers and route thread-local IO for a single cell execution."
        self.capture.reset()
        with self.capture.capture(allow_stdin=bool(allow_stdin), silent=silent): yield

    @contextmanager
    def output_context(self, *, allow_stdin: bool = False):
        "Live-capture stdout, stderr, and display events for out-of-cell handlers (such as comm callbacks) without resetting execute state."
        with self.capture.capture(allow_stdin=allow_stdin, silent=False): yield

    def _payloadpage_page(self, strg, start: int = 0, screen_lines: int = 0, pager_cmd=None):
        start = max(0, start)
        data = strg if isinstance(strg, dict) else {"text/plain": strg}
        payload = dict(source="page", data=data, start=start)
        self.ipy.payload_manager.write_payload(payload)

    def _show_in_pager(self, strg, start: int = 0, screen_lines: int = 0, pager_cmd=None):
        from IPython.core import page

        if self.ipy.display_page: return page.display_page(strg, start=start, screen_lines=screen_lines)
        return self._payloadpage_page(strg, start=start, screen_lines=screen_lines, pager_cmd=pager_cmd)

    async def _run_cell(self, code: str, silent: bool, store_history: bool):
        shell = self.ipy
        try:
            transformed = shell.transform_cell(code)
            exc_tuple = None
        except Exception:
            transformed = code
            exc_tuple = sys.exc_info()
        try: loop_running = asyncio.get_running_loop().is_running()
        except RuntimeError: loop_running = False
        should_run_async = shell.should_run_async(code, transformed_cell=transformed, preprocessing_exc_tuple=exc_tuple)
        _dbg(f"_run_cell: loop_running={loop_running}, should_run_async={should_run_async}")
        if loop_running and _asyncio_runner and shell.loop_runner is _asyncio_runner and should_run_async:
            res = None
            coro = shell.run_cell_async(code, store_history=store_history, silent=silent,
                transformed_cell=transformed, preprocessing_exc_tuple=exc_tuple)
            _dbg("_run_cell: awaiting async task")
            try: res = await coro
            except asyncio.CancelledError as exc: raise KeyboardInterrupt() from exc
            finally:
                shell.events.trigger("post_execute")
                if not silent: shell.events.trigger("post_run_cell", res)
            _dbg("_run_cell: async task done")
            return res
        with user_code(): return shell.run_cell(code, store_history=store_history, silent=silent)

    def _exc_to_error(self, exc: BaseException) -> dict:
        tb = traceback.format_exception(type(exc), exc, exc.__traceback__)
        return dict(ename=type(exc).__name__, evalue=str(exc), traceback=tb)

    def _op(self):
        "The operation in this execute's metadata, as `(name, params)`, or None for ordinary code"
        kernel = getattr(self.ipy, "kernel", None)
        md = kernel.get_parent().get("metadata", {}) if kernel else {}
        return next(((k, md[k]) for k in ops if k in md), None)

    async def _run_op(self, name, params):
        "Run operation `name`, publishing its result as this execute's `execute_result`"
        if (res := await run_op(self.ipy, name, params)) is None: return
        self.ipy.displayhook.last_execution_count = self.ipy.execution_count
        self.ipy.displayhook.write_format_data(*res)

    async def execute(self,
        code: str, # Python or IPython cell source to execute
        silent: bool = False, # Suppress live output and history when True
        store_history: bool = True, # Record cell in IPython history when True
        user_expressions: dict | str | None = None, # Optional dict (or JSON string) of expressions evaluated after execution
        allow_stdin: bool = False, # Allow `input()` and `getpass()` prompts during execution
        execution_count: int | None = None, # Explicit IPython execution counter for this cell
    ) -> dict: # Reply snapshot with `streams`, `display`, `result`, `result_metadata`, `error`, `user_expressions`, and `payload`
        "Execute `code` in IPython and return captured outputs or an `error` dict without raising. An operation in the request metadata runs instead of `code`."
        _dbg(f"execute start: {code[:30]!r}...")
        result = None
        raised = None
        if execution_count is not None: self.ipy.execution_count = execution_count
        try:
            self.debugger.trace_current_thread()
            if op := self._op(): await self._run_op(*op)
            else: result = await self._run_cell(code, silent=silent, store_history=store_history)
        # Only execution-level errors become execute_reply errors; process/task lifecycle BaseExceptions should propagate.
        except KeyboardInterrupt as exc:
            _dbg(f"execute: exception {type(exc).__name__}: {exc}")
            raised = exc
        except Exception as exc:
            _dbg(f"execute: exception {type(exc).__name__}: {exc}")
            raised = exc

        payload = self.capture.consume_payload()

        if raised is not None:
            snapshot = self.capture.snapshot(result=None, result_metadata={})
            return dict(**snapshot, error=self._exc_to_error(raised), user_expressions={}, payload=payload)

        error = None
        err = getattr(result, "error_in_exec", None) or getattr(result, "error_before_exec", None)
        if err is not None: error = dict(ename=type(err).__name__, evalue=str(err), traceback=self.ipy._last_traceback or [])
        elif self.ipy._last_traceback:  # a nested run_cell (or %tb) showed a traceback the reply won't carry: emit, don't drop
            self.capture.stderr.write(self.ipy.InteractiveTB.stb2text(self.ipy._last_traceback) + "\n")

        if user_expressions is None: user_expressions = {}
        user_expressions = _maybe_json(user_expressions) or {}
        user_expr = self.ipy.user_expressions(user_expressions) if error is None else {}

        result_meta = self.ipy.displayhook.last_metadata or {}
        snapshot = self.capture.snapshot(result=self.ipy.displayhook.last, result_metadata=result_meta)
        return dict(**snapshot, error=error, user_expressions=user_expr, payload=payload)

    def kernel_info(self) -> dict: # `kernel_info_reply` fields (`implementation`, `supported_features`, `language_info`)
        "Return `ipymini`'s contribution to `kernel_info_reply`: implementation identity, registered operations, and Python `language_info`."
        try: impl_version = version("ipymini")
        except PackageNotFoundError: impl_version = "0.0.0+local"
        pyver = ".".join(str(x) for x in sys.version_info[:3])
        return dict(implementation="ipymini", implementation_version=impl_version, banner="ipymini", supported_features=list(ops),
            language_info=dict(name="python", version=pyver, mimetype="text/x-python", file_extension=".py",
                pygments_lexer="python", codemirror_mode={"name": "ipython", "version": 3}, nbconvert_exporter="python"))

    def bind_kernel(self, kernel):
        "Attach `kernel` so `get_ipython().kernel`, live `execute_result` publishing, and comms route through it."
        self.ipy.kernel = kernel
        self.ipy.displayhook.sender = kernel.iopub.send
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
        "Set live stdout/stderr callback `(stream_name, text)`, or `None` to buffer."
        self.capture.set_stream_sender(sender)

    def set_display_sender(self, sender: Callable[[dict], None] | None):
        "Set live display callback receiving event dicts, or `None` to buffer."
        self.capture.set_display_sender(sender)

    def set_input_sender(self, sender: Callable[[str, bool], str]):
        "Replace the stdin input callback `(prompt, password) -> text` on the shell and capture layer."
        self.request_input = sender
        self.capture.set_input_sender(sender)

    def complete(self, code: str, cursor_pos: int | None = None) -> dict:
        "Return a Jupyter `complete_reply` dict for `code` at `cursor_pos` (default `len(code)`), with per-match `rank` in experimental metadata."
        if cursor_pos is None: cursor_pos = len(code)
        completions = [c for c in _rectify_completions(code, self.ipy.Completer.completions(code, cursor_pos))
            if not c.text.startswith("__") or "__" in code]
        start, end = (completions[0].start, completions[0].end) if completions else (cursor_pos, cursor_pos)
        exp = [dict(start=c.start, end=c.end, text=c.text, type=c.type, signature=c.signature, rank=_rank(c, self.ipy.user_ns))
            for c in completions]
        return dict(matches=[c.text for c in completions], cursor_start=start, cursor_end=end,
            metadata={experimental_completions_key: exp}, status="ok")

    def inspect(self,
        code: str, # Source buffer containing the expression to inspect
        cursor_pos: int | None = None, # Cursor offset in `code` (defaults to end of string)
        detail_level: int = 0, # IPython detail level (`0` for brief, `1` for full source)
    ) -> dict: # Jupyter `inspect_reply` dict with `status`, `found`, `data`, and `metadata`
        "Return IPython's inspection bundle for the name at `cursor_pos`, plus signature help as `application/json`."
        if cursor_pos is None: cursor_pos = len(code)
        name = token_at_cursor(code, cursor_pos)
        try: bundle = self.ipy.object_inspect_mime(name, detail_level=detail_level) if name else {}
        except KeyError: bundle = {}  # unknown name: a normal reply, as ipykernel
        if not self.ipy.enable_html_pager: bundle.pop("text/html", None)
        if sigs := sig_help(self.ipy, code, cursor_pos):
            bundle["application/json"] = sigs
            bundle.setdefault("text/plain", "\n".join(s["label"] for s in sigs['signatures']))
        return dict(status="ok", found=bool(bundle), data=bundle, metadata={})

    def is_complete(self, code: str) -> dict:
        "Report whether `code` is syntactically complete as `{'status': ...}` (`'complete'`, `'incomplete'`, `'invalid'`, `'unknown'`) plus `'indent'` when incomplete."
        tm = getattr(self.ipy, "input_transformer_manager", None)
        if tm is None: tm = self.ipy.input_splitter
        status, indent_spaces = tm.check_complete(code)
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
        "Return IPython history entries matching `hist_access_type`."
        if hist_access_type == "tail": hist = self.ipy.history_manager.get_tail(n, raw=raw, output=output, include_latest=True)
        elif hist_access_type == "range": hist = self.ipy.history_manager.get_range(session, start, stop, raw=raw, output=output)
        elif hist_access_type == "search": hist = self.ipy.history_manager.search(pattern, raw=raw, output=output, n=n, unique=unique)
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
