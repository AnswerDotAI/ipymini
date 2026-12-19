# ipymini.shell

`ipymini.shell` is the `ipycore` integration layer implementing `kernmini`'s Python shell contract:

- `ZMQInteractiveShell`: single shared `ipycore.InteractiveShell` subclass per kernel with `kernmini.user_code()`, `exec_guard`, `MiniDisplayFormatter`, and outer cell error suppression.
- `MiniShell`: thin per-session adapter owning its wire `execution_count`, `last_execution_result`, and `is_primary` flag, delegating execution, completion, inspection, completeness checking, history, comms, and DAP debugging to the shared shell.
- `make_shell_factory`: returns a `kernmini` session factory that calls `ipycore.install()`, creates one shared `ZMQInteractiveShell` and `Debugger` on first call, and returns `MiniShell` adapters for the primary session and each subshell.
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

- `execution_context(allow_stdin, silent)` / `output_context(allow_stdin=False)` — push a per-execution `LiveSink` onto `ipycore`'s ContextVar IO stack (and bind the session adapter for out-of-cell handlers such as comms).
- `execute(code, silent=False, store_history=True, user_expressions=None, allow_stdin=False, execution_count=None)` — runs code (or metadata operations `schemas`/`call`/`eval`) and returns `error`, `user_expressions`, and `payload`.
- `complete(code, cursor_pos=None)`, `inspect(code, cursor_pos=None, detail_level=0)`, `is_complete(code)`, `history(...)` — async/sync language services backed by `ipycore` and `jety`.
- `comm_info(target_name=None)`, `message(msg_type, content, buffers)` — comm discovery and inbound dispatch.
- `bind_kernel(kernel)`, `set_stream_sender(...)`, `set_display_sender(...)`, `set_input_sender(...)` — primary-session kernel wiring.
- `debug_request(request)`, `set_env(env)`, `shutdown()` — DAP handler, environment updates, and primary-only `jety.shutdown()`.

## License

Apache 2.
