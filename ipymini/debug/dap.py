"""Debug Adapter Protocol (DAP) handler backed by `debugpy` and `kernmini`'s `DapClient`.

Metadata commands (`configurationDone`, `debugInfo`, `dumpCell`, `inspectVariables`, `modules`, and `source`) run locally without starting `debugpy`. Calling `attach` or other stepping commands starts a localhost `debugpy` listener on demand and connects `DapClient`.
"""
# - order: 1
# - title: DAP debugger

import logging, os, sys, threading

from fastcore.basics import nested_idx
from fastcore.xtras import truncstr
from kernmini._native import DapClient

from .cells import DEBUG_HASH_SEED, debug_cell_filename, debug_tmp_directory

__all__ = ["Debugger"]


def _safe_repr(o, max_len=200):
    "`repr(o)`, truncated to `max_len` characters, or the error that `repr` raised"
    try: return truncstr(repr(o), max_len)
    except Exception as e: return f"<repr error: {e}>"

log = logging.getLogger("ipymini.debug")

def _arguments(request):
    args = request.get("arguments")
    return args if isinstance(args, dict) else {}


class Debugger:
    "Jupyter Debug Adapter Protocol (DAP) handler backed by `debugpy` and `kernmini`'s `DapClient`."

    def __init__(self,
        shell, # Shared `Shell` instance used for namespace and formatting
        event_callback=None, # Optional callable receiving DAP event dicts live; otherwise events queue per request
        *,
        kernel_modules: list[str] | None = None, # Internal file paths excluded from stepping when `filter_internal_frames=True`
        debug_just_my_code: bool = False, # True to exclude stdlib frames; False adds `DebugStdLib`
        filter_internal_frames: bool = True, # True to attach path exclusion rules for `kernel_modules`
    ):
        "Initialize DAP handler and lazy `debugpy` client state."
        self.shell = shell
        self.events = []
        self.event_callback = event_callback
        self.client = DapClient(self._handle_event)
        self.initialized = threading.Event()
        self.started = False
        self.adapter_started = False
        self.host = "127.0.0.1"
        self.port = None
        self.breakpoint_list = {}
        self.stopped_threads = set()
        self.traced_threads = set()
        self.kernel_modules = kernel_modules or []
        self.just_my_code = debug_just_my_code
        self.filter_internal_frames = filter_internal_frames
        self.empty_rich = {"data": {}, "metadata": {}}
        self.simple_handlers = dict(configurationDone=self._ok, debugInfo=self._debug_info, inspectVariables=self._inspect_variables,
            richInspectVariables=self._rich_inspect_variables, copyToGlobals=self._copy_to_globals,
            modules=self._modules, source=self._source, dumpCell=self._dump_cell)

    def _ensure_started(self):
        if self.adapter_started: return
        if self.port is None:
            import debugpy
            self.host, self.port = debugpy.listen(0)
        self.client.connect(self.host, self.port)
        self.adapter_started = True

    def _handle_event(self, msg: dict):
        event = msg.get("event")
        if event == "initialized": self.initialized.set()
        elif event in ("stopped", "continued"):
            thread_id = nested_idx(msg, "body", "threadId")
            if isinstance(thread_id, int):
                if event == "stopped": self.stopped_threads.add(thread_id)
                else: self.stopped_threads.discard(thread_id)
        if self.event_callback: self.event_callback(msg)
        else: self.events.append(msg)

    def process_request(self,
        request: dict, # Incoming DAP request dict containing `command`, optional `seq`, and `arguments`
    ) -> tuple[dict, list]: # `(response, events)` pair for the Jupyter `debug_reply` and queued DAP events
        "Dispatch a DAP `request` locally or through `debugpy` and return its response plus queued events."
        self.events = []
        return self._dispatch(request), self.events

    def _dispatch(self, request):
        command = request.get("command")
        if not isinstance(command, str) or not command: return self._fail(request, "missing command")
        if command in ("terminate", "disconnect"):
            if not self.adapter_started: return self._ok(request)
            try: return self._ok(request) if command == "terminate" else self.client.send_request(request)
            finally: self._reset_session()
        if handler := self.simple_handlers.get(command): return handler(request)
        self._ensure_started()
        if command == "attach": return self._attach(request)
        response = self.client.send_request(request)
        if command == "setBreakpoints" and response.get("success"):
            if src := nested_idx(request, "arguments", "source", "path"):
                bps = nested_idx(response, "body", "breakpoints") or []
                self.breakpoint_list[src] = [{"line": bp["line"]} for bp in bps if isinstance(bp, dict) and "line" in bp]
        return response

    def _attach(self, request):
        arguments = _arguments(request)
        arguments["connect"] = {"host": self.host, "port": self.port}
        arguments["logToFile"] = True
        if not self.just_my_code: arguments["debugOptions"] = ["DebugStdLib"]
        if self.filter_internal_frames and self.kernel_modules: arguments["rules"] = [{"path": path, "include": False} for path in self.kernel_modules]
        request["arguments"] = arguments
        req_seq, waiter = self.client.send_request_async(request)
        if self.initialized.wait(timeout=10.0):
            try: self._request("configurationDone")
            except TimeoutError: log.warning("debugpy configurationDone timed out")
        response = self.client.wait_for_response(req_seq, waiter)
        if response.get("success"): self.started = True
        return response

    def _reset_session(self):
        self.client.close()
        self.initialized.clear()
        self.started = False
        self.adapter_started = False
        self.breakpoint_list = {}
        self.stopped_threads = set()
        self.traced_threads.clear()

    def trace_current_thread(self):
        "Enable `debugpy` tracing on the current thread if an attach session is active and not yet traced."
        if not self.started: return
        thread_id = threading.get_ident()
        if thread_id in self.traced_threads: return
        import debugpy
        debugpy.trace_this_thread(True)
        self.traced_threads.add(thread_id)

    def _request(self, command, **arguments):
        self._ensure_started()
        return self.client.send_request(dict(type="request", command=command, arguments=arguments))

    def _response(self, request, success, body):
        return dict(type="response", request_seq=request.get("seq"), success=success, command=request.get("command"), body=body)

    def _ok(self, request, **body): return self._response(request, True, body)
    def _fail(self, request, message, body=None): return self._response(request, False, body or {}) | dict(message=message)

    def _dump_cell(self, request: dict) -> dict:
        "Write debug cell to disk and return its path."
        code = nested_idx(request, "arguments", "code") or ""
        file_name = debug_cell_filename(code)
        os.makedirs(os.path.dirname(file_name), exist_ok=True)
        with open(file_name, "w", encoding="utf-8") as f: f.write(code)
        return self._ok(request, sourcePath=file_name)

    def _debug_info(self, request: dict) -> dict:
        "Return debugInfo response."
        breakpoints = [{"source": key, "breakpoints": value} for key, value in self.breakpoint_list.items()]
        body = dict(isStarted=self.started, hashMethod="Murmur2", hashSeed=DEBUG_HASH_SEED)
        body.update(tmpFilePrefix=debug_tmp_directory() + os.sep, tmpFileSuffix=".py", breakpoints=breakpoints)
        body.update(stoppedThreads=list(self.stopped_threads), richRendering=True, exceptionPaths=["Python Exceptions"], copyToGlobals=True)
        return self._ok(request, **body)

    def _source(self, request: dict) -> dict:
        "Return source response."
        source_path = nested_idx(request, "arguments", "source", "path") or ""
        if source_path and os.path.isfile(source_path):
            with open(source_path, encoding="utf-8") as f: content = f.read()
            return self._ok(request, content=content)
        return self._fail(request, "source unavailable")

    def _inspect_variables(self, request: dict) -> dict:
        "Return a variables response from the user namespace, without shell hidden names or private names."
        ip = self.shell
        if ip is None: return self._fail(request, "no shell", body={"variables": []})
        variables = [dict(name=k, value=_safe_repr(v), type=type(v).__name__, evaluateName=k, variablesReference=0)
            for k, v in ip.user_vars().items()]
        return self._ok(request, variables=variables)

    def _rich_inspect_variables(self, request: dict) -> dict:
        "Return rich variable data, including frame-based rendering."
        args = _arguments(request)
        var_name = args.get("variableName")
        if not isinstance(var_name, str): return self._fail(request, "invalid variable name", body=self.empty_rich)
        if not var_name.isidentifier():
            if var_name in {"special variables", "function variables"}: return self._ok(request, **self.empty_rich)
            return self._fail(request, "invalid variable name", body=self.empty_rich)

        ip = self.shell
        if ip is None: return self._fail(request, "no shell", body=self.empty_rich)

        if self.stopped_threads and args.get("frameId") is not None:
            frame_id = args.get("frameId")
            if not isinstance(frame_id, int): return self._fail(request, "invalid frame", body=self.empty_rich)
            code = f"get_ipython().format({var_name})"
            try: reply = self._request('evaluate', expression=code, frameId=frame_id, context="clipboard")
            except TimeoutError: return self._fail(request, "timeout", body=self.empty_rich)
            if reply.get("success"):
                try: repr_data, repr_metadata = eval(nested_idx(reply, "body", "result") or "", {}, {})
                except (SyntaxError, NameError, TypeError, ValueError): repr_data, repr_metadata = {}, {}
                body = dict(data=repr_data or {}, metadata={k: v for k, v in (repr_metadata or {}).items() if k in (repr_data or {})})
                return self._ok(request, **body)
            return self._fail(request, "evaluate failed", body=self.empty_rich)

        if var_name in ip.ns:
            data, md = ip.format(ip.ns[var_name])
            return self._ok(request, data=data, metadata=md)
        return self._fail(request, "not found", body=self.empty_rich)

    def _copy_to_globals(self, request: dict) -> dict:
        "Copy a frame variable into globals via setExpression."
        args = _arguments(request)
        dst_var_name = args.get("dstVariableName")
        src_var_name = args.get("srcVariableName")
        src_frame_id = args.get("srcFrameId")
        if not (isinstance(dst_var_name, str) and isinstance(src_var_name, str) and isinstance(src_frame_id, int)):
            return self._fail(request, "invalid arguments")
        try: return self._request('setExpression', expression=f"globals()[{dst_var_name!r}]", value=src_var_name, frameId=src_frame_id)
        except TimeoutError: return self._fail(request, "timeout")

    def _modules(self, request: dict) -> dict:
        "Return module list for DAP `modules` request."
        args = _arguments(request)
        start = int(args.get("startModule") or 0)
        count = int(args.get("moduleCount") or 0)
        modules = []
        for i,(name,m) in enumerate(sys.modules.copy().items()):
            if name != getattr(m, "__name__", None): continue  # Skip aliases such as IPython.core.page for ipycore.page.
            path = getattr(getattr(m, "__spec__", None), "origin", None)
            if isinstance(path, str) and path.endswith(".py"): modules.append(dict(id=i, name=name, path=path))
        return self._ok(request, modules=modules[start:start+count if count else None], totalModules=len(modules))
