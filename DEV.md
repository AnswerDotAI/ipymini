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
- `ipymini/term/`: line-buffered live streams (`streams.py`) and `MiniDisplayFormatter` + `LiveSink` (`display.py`).
- `ipymini/debug/`: DAP/debugpy integration (`dap.py`) and `ipykernel`-compatible Murmur2 cell filenames (`cells.py`).
- `ipymini/__main__.py`: CLI entry and kernelspec installation.
- `tests/`: protocol and behavioral integration tests, including unmodified `jupyter_client` clients.

## Startup and sessions

`make_shell_factory()` constructs **one** shared `ZMQInteractiveShell`, calls `shell.install()` to claim process-wide application ownership (IPython shims, singleton instance, `__main__`, and permanent `builtins.get_ipython`/`display`), sets default `MPLBACKEND` to `ipycore.inline_backend_url()` without importing Matplotlib, installs `ipycore`'s process-wide ContextVar IO proxies via `ipycore.install_io(allow_stdin=False)`, and creates one shared `Debugger` on the first call. The first call returns the primary `MiniShell` adapter (`is_primary=True`), which binds the kernel proxy, senders, and primary teardown (including `jety.shutdown()`). Subsequent child subshell calls return lightweight `MiniShell` adapters (`is_primary=False`) sharing the same `ZMQInteractiveShell`, namespace, history, magics, extensions, formatters, `CommManager`, and `Debugger`.

Each adapter holds its own wire `execution_count` and `last_execution_result`. `ipycore` isolates per-execution state (wire count, active result, payloads) in `ExecutionContext` and stream/stdin/display/silent delivery in its ContextVar `IOSink` stack.

The primary session runs on a persistent `loopmini` loop in the Python main thread. Each child subshell runs on its own OS thread and persistent `loopmini` loop. `kernmini`'s Tokio runtime drives protocol and control work independently, so a synchronous Python cell cannot block the kernel engine or another subshell.

The executable requests process-group ownership. On POSIX this isolates the kernel and lets `kernmini` terminate user-created child processes during shutdown. `kernmini` also watches the original parent PID.

## Life of an execute request

The Rust engine validates and queues the request, publishes `busy` and `execute_input`, then calls `MiniShell.execute` inside `MiniShell.execution_context`. `execution_context` pushes a fresh per-execution `LiveSink` onto `ipycore`'s ContextVar IO stack so concurrent subshells and late background threads never share a stream buffer.

`MiniShell.execute` binds the session and wire `execution_count` once via `self.ipy.execution_context(...)` and runs the cell through `await self.ipy.run_cell_async(...)`. `ipycore` natively awaits async magics, and `ZMQInteractiveShell` enters `kernmini.user_code()` around synchronous transformation, parsing, compilation, evaluation, synchronous magics, display formatting, and `user_expressions` (never across `await`), entering any registered `exec_guard` in `guard_ast(code_ast)` for `guarded` requests before any statement runs.

`ipycore` formats expression results on the shell (including multiple top-level expressions when `ast_node_interactivity='all'`, while loops and blocks stay silent and `;` suppresses individual expressions) and delivers them through `LiveSink`, which flushes pending stream text before emitting `execute_result`. `MiniShell.execute` returns `error` (from `ExecutionResult.traceback`), `user_expressions`, and `payload`; `kernmini` publishes the reply before `idle`.

An interrupt raises `KeyboardInterrupt` inside `kernmini.user_code()` for synchronous code or cancels an `await` task via `asyncio.CancelledError`, which propagates to `kernmini` and is reported as `KeyboardInterrupt`.

## Kernel operations

`kernmini`'s `DEV.md` specifies three kernel operations: `schemas`, `call`, and `eval`. A client sends one as an execute with empty `code` and names the operation in the execute's metadata. `MiniShell.execute` reads the metadata from `get_ipython().kernel.get_parent()` and runs the operation in place of the cell. `kernel_info()` lists the three operations in `supported_features`.

`shell/ops.py` implements them with `fastcore.funccall`:

- `schemas` builds each named tool's JSON schema with `get_schema_nm`. Names stay as written, such as `calc.add`.
- `call` runs a tool with `call_func`, then awaits the result through `shell.run_awaitable(...)` so synchronous segments inside async tools stay interruptible. Prints and displays stream live as usual.
- `eval` evaluates each expression in `user_ns` without awaiting and returns one `user_expressions` record per expression.

`ipymini` formats `call` and `eval` results with `MiniDisplayFormatter`, passing through plain `str` and binary MIME bytes detected by `fastcore.xtras.detect_mime`, base64-encoding any `bytes` MIME values, and preserving `full: true` metadata when `obj.full is True`.

## Output, input, and context

`ipycore.install_io(allow_stdin=False)` installs process-wide ContextVar dispatchers once on `sys.stdout`, `sys.stderr`, `builtins.input`, `getpass.getpass`, `threading.Thread.start`, and `ThreadPoolExecutor.submit`. Child threads and pooled tasks inherit the active `IOSink` (streams, stdin handler, display delivery) and `ipycore` execution context whenever a sink is active. `ipycore` owns `get_ipython()`, and `%%capture`, `capture_output`, and offline `CaptureShell` runs all push isolated `CaptureSink` instances onto the same ContextVar stack without mutating global streams.

`MiniDisplayFormatter` (a `DisplayFormatter` subclass in `term/display.py`, with no monkeypatching) attaches `full: true` when `obj.full is True` and merges MRO-matched `ipymini.term.display.type_metadata` entries (such as `text/html.prose` registered by Rustygate). `LiveSink` flushes pending `MiniStream` text before stdin prompts and before emitting display, `execute_result`, and `clear_output` events live, dropping output during `silent=True` runs.

The adapter's input callback crosses into Rust, which sends `input_request` to the client and blocks only the calling Python thread until `input_reply`. An interrupt aborts the request with `KeyboardInterrupt`.

## Concurrent execution

Each language session executes one cell at a time. Completion, inspection, history, comms, debugging, and control requests remain responsive while it runs.

`subshell()` temporarily routes subsequent execute requests from the same client session to a child subshell on its own thread and loop while sharing the kernel's single `ZMQInteractiveShell`. `sidecar()` uses the same routing mechanism on the persistent named `sidecar` subshell. Both helpers are available through `from ipymini import sidecar, subshell` and `get_ipython().kernel`.

`kernmini` also recognizes `priority` and `hold` execute metadata.

## Comms

`MiniShell.comm_info` and `MiniShell.message` adapt the standalone `comm` package to `kernmini`'s language boundary. `shell/comms.py` publishes outbound comm messages directly through `kernel.iopub.send(...)` using `kernmini`'s active execution sink. Inbound comm messages run under `MiniShell.output_context()`, binding the session adapter in `ipycore`'s `ContextVar` so callbacks read that session's latest `execution_count` and `last_execution_result` while attributing output to the inbound comm message.

## Completion, inspection, and history

`MiniShell.complete`, `MiniShell.inspect`, `MiniShell.is_complete`, and `MiniShell.history` delegate directly to `ipycore`:

- `complete` awaits `shell.acomplete(code, cursor_pos)` (handling `%`/`%%` magics, filesystem paths with `path`/`folder` types, and `jety` live + static `ty` completions), preserving ranked order, spans (including dict keys where `end > cursor_pos`), and standard `_jupyter_types_experimental` metadata (`start`, `end`, `text`, `type`, `signature`).
- `inspect` awaits `shell.ainspect(code, cursor_pos, detail_level)` once, returning `text/plain` help (with `fastcore.docments`) and Monaco camelCase `application/json` signature help (`signatures`, `parameters` with `{label, documentation: {value}}`, `activeSignature`, and `activeParameter` omitted when unmatched).
- Inline `?` and `??` help runs through `ipycore` and publishes inline `display_data` (honouring `show_in_pager` hooks such as Rustygate's), with no legacy `page` payload.
- History is append-ordered and in-memory on `ipycore`'s `HistoryManager` (`tail`, `range`, `search`, cleared on restart).

## Debugging

`debug/dap.py` implements Python-specific Jupyter DAP requests in front of `debugpy`, holding a direct reference to the shared `ZMQInteractiveShell` so control-channel requests (including Solveit's `inspectVariables` sidebar) work on threads with no active execution. `kernmini`'s Rust `DapClient` owns byte-framed TCP, request correlation, timeouts, events, and connection failure.

`inspectVariables` lists `user_ns` without `user_ns_hidden` names (`In`, `Out`, etc.) or names starting with `_`, formatting each value with `repr` truncated to 200 characters. `debug/cells.py` hashes cell source with `ipykernel`'s Murmur2 algorithm and seed (`KERNMINI_CELL_NAME` overrides the filename).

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
