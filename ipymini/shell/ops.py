"""Metadata-driven kernel operations (`schemas`, `call`, and `eval`) sent in `execute_request` metadata in place of code.

Clients declare an operation via execute metadata so `MiniShell` can inspect tool schemas, evaluate expressions, or invoke callables in `shell.ns` without polluting cell code history.
"""
# - order: 3
# - title: Metadata operations

from fastcore.funccall import call_func, get_schema_nm
from fastcore.xtras import detect_mime

from ..term.display import full_metadata

__all__ = ["run_op", "dispatch_op", "fmt_result", "ops"]

ops = ("schemas", "call", "eval")


async def dispatch_op(shell, metadata) -> bool:
    "Run and publish a metadata operation. Return False only if no operation matched."
    name = next((k for k in ops if k in metadata), None)
    if name is None: return False
    result = await run_op(shell, name, metadata[name])
    if result is not None: shell.publish_result(*result)
    return True


async def run_op(
    shell,      # Active `Shell`
    name: str,  # Operation name (`'schemas'`, `'eval'`, or `'call'`)
    params,     # Operation parameters (list of names/expressions, or `{'name': ..., 'args': ...}` for `'call'`)
) -> tuple[dict, dict] | None: # `(mime_bundle, metadata)`, or `None` when a `'call'` returns `None`
    "Execute metadata operation `name` inside `shell.user_code()` (interruptible) and format its result."
    with shell.user_code():
        if name == "schemas": return {"application/json": {n: _schema(shell.ns, n) for n in params}}, {}
        if name == "eval": return {"application/json": {e: _eval(shell, e) for e in params}}, {}
        res = call_func(params["name"], params["args"], shell.ns)
    res = await shell.run_awaitable(res)
    if res is None: return None
    with shell.user_code(): return fmt_result(shell, res)


def fmt_result(shell, obj) -> tuple[dict, dict]:
    "Format `obj` into a `(mime_bundle, metadata)` tuple (passing through `str` and detected binary MIME bytes; `kernmini` base64-encodes `bytes` on serialization)."
    mime = "text/plain" if isinstance(obj, str) else detect_mime(obj) if isinstance(obj, bytes) else None
    if not mime: return shell.format(obj)
    data = {mime: obj}
    return data, full_metadata(obj, data, {})


def _schema(ns, name):
    "Schema of tool `name` in `ns`, or a message saying why there is none."
    try: return get_schema_nm(name, ns, pname="parameters", evalable=True, skip_hidden=True)
    except (KeyError, AttributeError): return f"`{name}` not found. Did you run it?"
    except Exception as e: return f"`{name}`: {e}."


def _eval(shell, expr):
    "`user_expressions` record for `expr`, evaluated in the user namespace without awaiting."
    try:
        obj = eval(expr, shell.ns)
        data, md = fmt_result(shell, obj)
    except Exception as e: return dict(status="error", **shell.format_error(e))
    return dict(status="ok", data=data, metadata={**md, "type": type(obj).__name__})
