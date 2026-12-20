# ipymini.shell

`ipymini.shell` is the `ipycore` integration layer implementing `kernmini`'s Python shell contract:

- `ZMQInteractiveShell`: single shared `ipycore.Shell` subclass per kernel named `ZMQInteractiveShell` for third-party notebook detection.
- `MiniShell`: thin per-session adapter holding its `ipycore.Session`, `kernmini` kernel handle, and `is_primary` flag, delegating execution, completion, inspection, completeness checking, history, comms, and DAP debugging to the shared shell.
- `make_shell_factory`: returns a `kernmini` session factory that creates and installs one shared `ZMQInteractiveShell` (configured with `kernmini.user_code`, Murmur2 `code_name`, `guard_ast`, `CommandGroup`, and `full_metadata`) and `Debugger` on first call, returning `MiniShell` adapters for the primary session and each subshell.
- `get_comm_manager` / `set_kernel`: binds the global `comm` backend to the running kernel so outbound comms publish through `kernmini`'s active IOPub sink.

## API

### `make_shell_factory`

```python
from kernmini import run_kernel
from ipymini.shell import make_shell_factory

run_kernel(connection_file, make_shell_factory(), own_process_group=True)
```

### `MiniShell`

Key methods implementing `kernmini`'s language boundary:

- `output_context(allow_stdin=False)` — bind session state and a `LiveSink` onto `ipycore`'s ContextVar stack for out-of-cell handlers such as comms.
- `execute(code, silent=False, store_history=True, user_expressions=None, allow_stdin=False, execution_count=None)` — binds the session and `LiveSink` once, runs code (or metadata operations `schemas`/`call`/`eval`), and returns `error`, `user_expressions`, and `payload`.
- `complete(code, cursor_pos=None)`, `inspect(code, cursor_pos=None, detail_level=0)`, `is_complete(code)`, `history(...)` — async/sync language services backed by `ipycore` and `jety`.
- `comm_info(target_name=None)`, `message(msg_type, content, buffers)` — comm discovery and inbound dispatch.
- `bind_kernel(kernel)` — attaches `kernmini`'s `NativeKernel` handle (`stream`, `request_input`, `iopub`, `current_metadata`) for this session and primary comm/shell wiring.
- `debug_request(request)`, `set_env(env)`, `shutdown()` — DAP handler, environment updates, and teardown closing session-owned Matplotlib figures (plus primary-only `jety.shutdown()`).

## License

Apache 2.
