"""Metadata-driven kernel operations (`schemas`, `call`, and `eval`) sent in `execute_request` metadata in place of code.

Clients declare an operation via execute metadata so `MiniShell` can inspect tool schemas, evaluate expressions, or invoke callables in `user_ns` without polluting cell code history.
"""
# - order: 3
# - title: Metadata operations

import traceback
from binascii import b2a_base64

from fastcore.aio import maybe_await
from fastcore.funccall import call_func, get_schema_nm
from fastcore.xtras import detect_mime
from kernmini import user_code

from ..term.display import full_metadata

__all__ = ["run_op", "fmt_result", "ops"]

ops = ("schemas", "call", "eval")


async def run_op(
    ipy,        # Active IPython `InteractiveShell`
    name: str,  # Operation name (`'schemas'`, `'eval'`, or `'call'`)
    params,     # Operation parameters (list of names/expressions, or `{'name': ..., 'args': ...}` for `'call'`)
) -> tuple[dict, dict] | None: # `(mime_bundle, metadata)`, or `None` when a `'call'` returns `None`
    "Execute metadata operation `name` inside `kernmini.user_code()` (interruptible) and format its result."
    with user_code():
        if name == "schemas": return {"application/json": {n: _schema(ipy.user_ns, n) for n in params}}, {}
        if name == "eval": return {"application/json": {e: _eval(ipy, e) for e in params}}, {}
        res = call_func(params["name"], params["args"], ipy.user_ns)
    res = await maybe_await(res)
    return None if res is None else fmt_result(ipy, res)


def fmt_result(
    ipy, # Active IPython `InteractiveShell`
    obj, # Python object to serialize into a MIME display bundle
) -> tuple[dict, dict]: # `(mime_bundle, metadata)` with binary MIME values base64-encoded
    "Format `obj` into a Jupyter MIME bundle and metadata dict (passing through `str` and detected binary MIME bytes)."
    if isinstance(obj, str): data, md = {"text/plain": obj}, {}
    elif isinstance(obj, bytes) and (mime := detect_mime(obj)): data, md = {mime: obj}, {}
    else: data, md = ipy.display_formatter.format(obj)
    data = {k: b2a_base64(v, newline=False).decode() if isinstance(v, bytes) else v for k, v in data.items()}
    return data, full_metadata(obj, md)


def _schema(ns, name):
    "Schema of tool `name` in `ns`, or a message saying why there is none."
    try: return get_schema_nm(name, ns, pname="parameters", evalable=True, skip_hidden=True)
    except (KeyError, AttributeError): return f"`{name}` not found. Did you run it?"
    except Exception as e: return f"`{name}`: {e}."


def _eval(ipy, expr):
    "`user_expressions` record for `expr`, evaluated in the user namespace without awaiting."
    try:
        obj = eval(expr, ipy.user_ns)
        data, md = fmt_result(ipy, obj)
    except Exception as e: return dict(status="error", ename=type(e).__name__, evalue=str(e), traceback=traceback.format_exception(e))
    return dict(status="ok", data=data, metadata={**md, "type": type(obj).__name__})
