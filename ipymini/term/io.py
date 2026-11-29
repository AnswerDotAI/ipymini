"""ContextVar-backed stdout, stderr, stdin, and `get_ipython` routing across concurrent shell threads.

Calling `thread_local_io` lazily installs process-wide hooks on `sys.stdout`, `sys.stderr`, `builtins.input`, `getpass.getpass`, `get_ipython`, `threading.Thread.start`, and `ThreadPoolExecutor.submit` so child threads and pooled tasks inherit the active execution's IO context. Calling `input()` or `getpass()` when `allow_stdin=False` or no input handler is active raises `StdinNotImplementedError`.
"""
# - order: 4
# - title: Thread-local IO

import builtins, contextvars, functools, getpass, sys, threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Callable

import IPython
from IPython.core import getipython as _getipython_mod
from IPython.core.error import StdinNotImplementedError

__all__ = ["thread_local_io", "StdinNotImplementedError", "io_state"]

class _ThreadLocalStream:
    def __init__(self, name: str, default): self.name, self.default = name, default

    def _target(self): return io_state.get(self.name) or self.default

    def write(self, value)->int:
        t = self._target()
        return 0 if t is None else t.write(value)

    def writelines(self, lines)->int:
        total = 0
        for line in lines: total += self.write(line) or 0
        return total

    def flush(self):
        t = self._target()
        if t is not None and hasattr(t, "flush"): t.flush()

    def isatty(self)->bool:
        t = self._target()
        return bool(getattr(t, "isatty", lambda: False)())

    def __getattr__(self, k): return getattr(self._target(), k)


_chans = ("shell", "stdout", "stderr", "request_input", "allow_stdin")
_ctx_attr = "_ipymini_context"


class _ThreadLocalIO:
    def __init__(self):
        "Capture original IO hooks and prepare thread-local state."
        self.installed = False
        self.vars = {name: contextvars.ContextVar(f"ipymini.{name}", default=None) for name in _chans}
        self.orig_stdout = sys.stdout
        self.orig_stderr = sys.stderr
        self.orig_input = builtins.input
        self.orig_getpass = getpass.getpass
        self.orig_get_ipython = _getipython_mod.get_ipython if _getipython_mod is not None else None
        self.orig_thread_start = None
        self.orig_submit = None

    def install(self):
        "Install thread-local stdout/stderr/input/getpass/get_ipython hooks."
        self.installed = True
        self.orig_stdout = sys.stdout if not isinstance(sys.stdout, _ThreadLocalStream) else self.orig_stdout
        self.orig_stderr = sys.stderr if not isinstance(sys.stderr, _ThreadLocalStream) else self.orig_stderr
        self.orig_input = builtins.input if builtins.input is not _thread_local_input else self.orig_input
        self.orig_getpass = getpass.getpass if getpass.getpass is not _thread_local_getpass else self.orig_getpass
        if _getipython_mod is not None:
            current_get = _getipython_mod.get_ipython
            self.orig_get_ipython = current_get if current_get is not _thread_local_get_ipython else self.orig_get_ipython
            _getipython_mod.get_ipython = _thread_local_get_ipython
        IPython.get_ipython = _thread_local_get_ipython
        builtins.get_ipython = _thread_local_get_ipython
        self._install_thread_context()
        self._install_executor_context()
        sys.stdout = _ThreadLocalStream("stdout", self.orig_stdout)
        sys.stderr = _ThreadLocalStream("stderr", self.orig_stderr)
        builtins.input = _thread_local_input
        getpass.getpass = _thread_local_getpass

    def _install_thread_context(self):
        "Capture active ContextVars at thread start and run the thread body inside that context."
        if self.orig_thread_start is not None: return
        self.orig_thread_start = threading.Thread.start
        orig_start = self.orig_thread_start

        def _start(thread):
            setattr(thread, _ctx_attr, contextvars.copy_context())
            orig_run = thread.run

            def _run(*a, **k):
                ctx = getattr(thread, _ctx_attr, None)
                if ctx is None: return orig_run(*a, **k)
                try: return ctx.run(orig_run, *a, **k)
                finally:
                    setattr(thread, _ctx_attr, None)
                    if getattr(thread, "run", None) is _run: del thread.run

            thread.run = _run
            try: return orig_start(thread)
            except Exception:
                setattr(thread, _ctx_attr, None)
                if getattr(thread, "run", None) is _run: del thread.run
                raise

        threading.Thread.start = _start

    def _install_executor_context(self):
        "Run each pooled work item in the context captured at submit time: worker threads persist across logical tasks."
        if self.orig_submit is not None: return
        self.orig_submit = ThreadPoolExecutor.submit
        orig_submit = self.orig_submit

        def _submit(executor, fn, /, *args, **kwargs):
            return orig_submit(executor, functools.partial(contextvars.copy_context().run, fn), *args, **kwargs)

        ThreadPoolExecutor.submit = _submit

    def get(self, name: str): return self.vars[name].get()

    def _bind_shell(self, shell):
        if shell is None: return
        for ns in (getattr(shell, "user_ns", None), getattr(shell, "user_global_ns", None)):
            if isinstance(ns, dict): ns["get_ipython"] = _thread_local_get_ipython

    def push(self, shell, stdout, stderr, request_input: Callable[[str, bool], str], allow_stdin: bool)->dict:
        "Set per-thread IO bindings; returns the previous bindings."
        self.install()
        self._bind_shell(shell)
        args = locals()
        prev = {name: self.vars[name].set(args[name]) for name in _chans}
        return prev

    def pop(self, prev: dict):
        "Restore IO bindings from `prev`."
        for name in _chans: self.vars[name].reset(prev[name])


io_state = _ThreadLocalIO()


def _thread_local_get_ipython():
    shell = io_state.get("shell")
    if shell is not None: return shell
    if io_state.orig_get_ipython is None: return None
    return io_state.orig_get_ipython()


def _thread_local_input(prompt: str = "")->str:
    "Route input() through kernel stdin handler using `prompt`."
    handler = io_state.get("request_input")
    allow = bool(io_state.get("allow_stdin"))
    if handler is None or not allow:
        msg = "raw_input was called, but this frontend does not support input requests."
        raise StdinNotImplementedError(msg)
    return handler(str(prompt), False)


def _thread_local_getpass(prompt: str = "Password: ", stream=None)->str:
    "Route getpass() through stdin handler using `prompt`."
    handler = io_state.get("request_input")
    allow = bool(io_state.get("allow_stdin"))
    if handler is None or not allow:
        msg = "getpass was called, but this frontend does not support input requests."
        raise StdinNotImplementedError(msg)
    return handler(str(prompt), True)


@contextmanager
def thread_local_io(
    shell, # IPython shell instance returned by `get_ipython()` inside this context
    stdout, # Stream object handling `sys.stdout` writes
    stderr, # Stream object handling `sys.stderr` writes
    request_input: Callable[[str, bool], str], # Callback `(prompt, password) -> text` for `input()` and `getpass()`
    allow_stdin: bool, # Allow stdin calls; `False` raises `StdinNotImplementedError`
):
    "Bind `stdout`, `stderr`, `input`, `getpass`, and `get_ipython` for the current context and spawned threads."
    io_state.install()
    prev = io_state.push(shell, stdout, stderr, request_input, allow_stdin)
    try: yield
    finally: io_state.pop(prev)
