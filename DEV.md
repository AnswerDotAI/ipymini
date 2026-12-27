# Developer guide

`ipymini` supplies Python language semantics to the Rust [kernmini](https://github.com/AnswerDotAI/kernmini) engine. `ipycore` handles execution, in-memory history, display, magics, extensions, inline Matplotlib, and supported `IPython` imports. `jety` (with `ty`) handles completion, inspection, and signature help. `kernmini` handles Jupyter transport, messages, queues, output, stdin, interrupts, subshells, and lifecycle.

User-facing installation and kernelspec instructions are in `README.md`. `kernmini`'s `DEV.md` documents the language boundary and protocol engine.

## Project goals

- Keep the Jupyter engine in Rust (`kernmini`) and Python shell semantics in `ipycore` and `jety`.
- Match `ipykernel` where clients can tell: message content, output ordering, history, inspection, completion, comms, debugging, and interrupts.
- Run without `IPython`, `ipykernel`, `Jedi`, `prompt-toolkit`, `Pygments`, or `traitlets` at runtime, even if those packages are installed in the environment.

## Source layout

- `ipymini/kernel.py`: `run_kernel` passing `make_shell_factory()` to `kernmini.run_kernel`.
- `ipymini/shell/`: the `ipycore` language adapter (`ZMQInteractiveShell`, `MiniShell`, `make_shell_factory`), kernel operations (`ops.py`), and comm binding (`comms.py`).
- `ipymini/term/`: shared line-buffered live streams (`streams.py`) and `LiveSink` + `full_metadata` (`display.py`).
- `ipymini/debug/`: DAP/debugpy integration (`dap.py`) and `ipykernel`-compatible Murmur2 cell filenames (`cells.py`).
- `ipymini/__main__.py`: CLI entry and kernelspec installation.
- `tests/`: protocol and behavioral integration tests, including unmodified `jupyter_client` clients.

## Startup and sessions

`make_shell_factory()` constructs **one** shared `ZMQInteractiveShell` (`ipycore.Shell` subclass configured with `kernmini.user_code`, Murmur2 `code_name`, `guard_ast`, and `CommandGroup` `wrap_command`), calls `shell.install()` to claim process-wide application ownership (IPython shims, singleton instance, `__main__`, and permanent `builtins.get_ipython`/`display`), registers `full_metadata` via `shell.register_metadata(object, full_metadata)`, sets default `MPLBACKEND` to `ipycore.inline_backend_url()` without importing Matplotlib, installs `ipycore`'s process-wide ContextVar IO proxies via `ipycore.install_io(allow_stdin=False)`, and creates one shared `Debugger` on the first call. The first call returns the primary `MiniShell` adapter (`is_primary=True`) holding `shell.default_session`, binding the primary kernel proxy and teardown (`session.close()` plus `jety.shutdown()`). Subsequent child subshell calls return lightweight `MiniShell` adapters (`is_primary=False`) with their own `shell.new_session()` and `NativeKernel` handle while sharing the same `ZMQInteractiveShell`, namespace, history, magics, extensions, formatters, `CommManager`, and `Debugger`; deleting a subshell calls `session.close()` to release its Matplotlib figures without touching `jety`.

Each adapter holds its own `ipycore.Session` (`execution_count` and `last_result`) and `NativeKernel` handle (`stream`, `request_input`, `iopub`, `current_metadata`). `ipycore` isolates per-request state (bound session, wire count, payloads) via `session.bind(...)`, per-cell state via its internal run context, and stream/stdin/display/silent delivery via its ContextVar `IOSink` stack.

The main shell and the subshells run on separate threads. All subshells use the same persistent event loop. A suspended child lets siblings run, and they can share an async client across sessions. Blocking Python in one child blocks the others, but not the main loop or kernmini's Tokio router.

The executable requests process-group ownership. On POSIX this isolates the kernel and lets `kernmini` terminate user-created child processes during shutdown. `kernmini` also watches the original parent PID.

## Life of an execute request

The Rust engine validates and queues the request, publishes `busy` and `execute_input`, then calls `MiniShell.execute`. `execute` creates a fresh per-request `LiveSink` and binds the session, sink, and wire `execution_count` once via `self.session.bind(sink, count=execution_count)` so concurrent subshells and late background threads never share a stream buffer.

Inside that binding, `MiniShell.execute` runs the cell through `await self.ipy.arun(...)`. `ipycore` natively awaits async magics, enters `kernmini.user_code()` around synchronous transformation, parsing, compilation, evaluation, synchronous magics, display formatting, and `user_expressions` (never across `await`), enters any registered `exec_guard` via `guard_ast` for `guarded` requests before any statement runs, and wraps shell commands in `CommandGroup`.

`ipycore` formats expression results on the shell (including multiple top-level expressions when `interactivity='all'`, while loops and blocks stay silent and `;` suppresses individual expressions) and delivers them through `LiveSink`, which flushes pending stream text before emitting `display_data`, `update_display_data`, `clear_output`, and `execute_result` via `kernel.iopub.send`. `MiniShell.execute` and `ops.py` route error rendering through `Shell.format_error(...)` inside `user_code()` while the session binding is active and return `error`, `user_expressions`, and `ctx.payloads`; `kernmini` publishes the reply before `idle`.

`ZMQInteractiveShell.run_awaitable` uses `kernmini.await_user_code` for cells, magics and kernel operations. An interrupt raises `KeyboardInterrupt` inside `kernmini.user_code()` for synchronous code or cancels an `await` task via `asyncio.CancelledError`, which propagates to `kernmini` and is reported as `KeyboardInterrupt`.

## Kernel operations

`kernmini`'s `DEV.md` specifies three kernel operations: `schemas`, `call`, and `eval`. A client sends one as an execute with empty `code` and names the operation in the execute's metadata. `MiniShell.execute` reads the metadata from `kernel.current_metadata()` and runs the operation in place of the cell. `kernel_info()` lists the three operations in `supported_features`.

`shell/ops.py` implements them with `fastcore.funccall`:

- `schemas` builds each named tool's JSON schema with `get_schema_nm`. Names stay as written, such as `calc.add`.
- `call` runs a tool with `call_func`, then awaits the result. Prints and displays stream live as usual.
- `eval` evaluates each expression in `user_ns` without awaiting and returns one `user_expressions` record per expression.

`ipymini` formats `call` and `eval` results with `shell.format`, passing through plain `str` and binary MIME bytes detected by `fastcore.xtras.detect_mime`, applying [the usual metadata rules](#output-input-and-context), and leaving `bytes` base64 encoding to `kernmini`'s JSON serializer (`fastcore.nbio.jupyter_json_default`).

## Output, input, and context

`ipycore.install_io(allow_stdin=False)` installs process-wide ContextVar dispatchers once on `sys.stdout`, `sys.stderr`, `builtins.input`, `getpass.getpass`, `threading.Thread.start`, and `ThreadPoolExecutor.submit`. Child threads and pooled tasks inherit the active `IOSink` (streams, stdin handler, display delivery) and `ipycore` execution context whenever a sink is active. `ipycore` owns `get_ipython()`, and `%%capture`, `capture_output`, and offline `CaptureShell` runs all push isolated `CaptureSink` instances onto the same ContextVar stack without mutating global streams.

`full_metadata` (registered via `shell.register_metadata(object, full_metadata)`) sets `full: true` if the object or its `text/plain` representation has `full = True`. Return `fastcore.basics.FullString` from `__repr__` to mark a standalone result without marking a collection that contains it. Per-type metadata such as Rustygate's `text/html.prose` still applies. `LiveSink` shares one `LineBuffer` across `stdout` and `stderr` so partial output flushes in order on stream switches (`stdout` ↔ `stderr`), before stdin prompts, and before emitting display, `execute_result`, and `clear_output` events live, dropping output during `silent=True` runs.

`LiveSink` streams via `kernel.stream`, emits display/result/clear messages via `kernel.iopub.send`, and requests stdin via `kernel.request_input`, which crosses into Rust to send `input_request` and block only the calling Python thread until `input_reply`. An interrupt aborts the request with `KeyboardInterrupt`.

## Concurrent execution

Each language session executes one cell at a time. Kernmini calls `complete` and `inspect` on blocking workers, independently of both execution loops. Native code holding the GIL can still delay replies.

From the main shell, `subshell()` temporarily routes subsequent execute requests from that client session to a new child. `sidecar()` uses the same routing mechanism on the persistent named `sidecar` subshell. Both helpers are available through `from ipymini import sidecar, subshell` and `get_ipython().kernel`.

`kernmini` also recognizes `priority` and `hold` execute metadata.

## Comms

`MiniShell.comm_info` and `MiniShell.message` adapt the standalone `comm` package to `kernmini`'s language boundary. `shell/comms.py` publishes outbound comm messages directly through `kernel.iopub.send(...)` using `kernmini`'s active execution sink. Inbound comm messages run under `MiniShell.output_context()`, binding the session adapter in `ipycore`'s `ContextVar` so callbacks read that session's latest `execution_count` and `last_execution_result` while attributing output to the inbound comm message.

## Completion, inspection, and history

`MiniShell.complete`, `MiniShell.inspect`, `MiniShell.is_complete`, and `MiniShell.history` delegate directly to `ipycore`:

- `complete` calls `shell.complete(code, cursor_pos)` (handling `%`/`%%` magics, filesystem paths with `path`/`folder` types, and `jety` live + static `ty` completions), preserving ranked order, spans (including dict keys where `end > cursor_pos`), and standard `_jupyter_types_experimental` metadata (`start`, `end`, `text`, `type`, `signature`).
- `inspect` calls `shell.inspect(code, cursor_pos, detail_level)`, returning `text/plain` help (with `fastcore.docments`) and Monaco camelCase `application/json` signature help (`signatures`, `parameters` with `{label, documentation: {value}}`, `activeSignature`, and `activeParameter` omitted when unmatched).
- Inline `?` and `??` help runs through `ipycore` and publishes inline `display_data` (honouring `show_in_pager` hooks such as Rustygate's), with no legacy `page` payload.
- History is append-ordered and in-memory on `ipycore`'s `HistoryManager` (`tail`, `range`, `search`, cleared on restart).

## Debugging

`debug/dap.py` implements Python-specific Jupyter DAP requests in front of `debugpy`, holding a direct reference to the shared `ZMQInteractiveShell` so control-channel requests (including Solveit's `inspectVariables` sidebar) work on threads with no active execution. `kernmini`'s Rust `DapClient` owns byte-framed TCP, request correlation, timeouts, events, and connection failure.

`inspectVariables` lists `shell.user_vars()` (excluding `_`-prefixed names and unchanged hidden bindings like `In` and `Out`), formatting each value with `repr` truncated to 200 characters. `debug/cells.py` hashes cell source with `ipykernel`'s Murmur2 algorithm and seed (`KERNMINI_CELL_NAME` overrides the filename).

## Environment variables

- `KERNMINI_CELL_NAME`: override the debugger cell filename.
- `KERNMINI_HOLD_TIMEOUT`: held-execution backstop in seconds, default 3600.
- `KERNMINI_IOPUB_QMAX`: Rust IOPub queue capacity, default 10000.

`MiniShell.set_env` handles `kernmini`'s control `set_env_request` by updating `os.environ` in place (`None` removes the variable).

## Tests

Run non-slow tests:

```bash
pytest -q
```

Run the full suite once, including slow lifecycle stories:

```bash
tools/run_tests.sh
```

The vanilla-client compatibility tests use unmodified `jupyter_client`. Most protocol stories use `ConKernelClient` through `tests/aclient.py`; use the raw `tests/kernel_utils.py` harness only when the client or transport shape is the subject.

Prefer narrative protocol tests over unit tests of private machinery. Avoid sleeps where a protocol event can provide synchronization.

## Style and releases

Use fastai Python style and run `chkstyle` after Python edits. Release through the repository's fastship workflow.
