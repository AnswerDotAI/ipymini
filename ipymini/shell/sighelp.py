"""LSP-style signature help for the function call at a cursor position.

Resolves live callables in `ipy.user_ns` via `inspect.signature` first, falling back to `jedi` static analysis for functions defined inside the current unexecuted cell.
"""
# - order: 4
# - title: Signature help

import inspect, io, tokenize
import jedi
from IPython.utils.tokenutil import token_at_cursor

__all__ = ["sig_help"]


def sig_help(
    ipy,             # Active IPython `InteractiveShell`
    code: str,       # Cell source text containing the call
    cursor_pos: int, # 0-based character offset of the cursor in `code`
) -> dict: # Dict with `signatures`, `activeSignature`, and `activeParameter`, or `{}` when unavailable
    "Return signature help for the innermost call at `cursor_pos` in `code`."
    sigs = _sig_dyn(ipy, code, cursor_pos) or _sig_jedi(ipy, code, cursor_pos)
    return dict(signatures=sigs, activeSignature=0, activeParameter=sigs[0]['activeParameter']) if sigs else {}


def _param_idx(code, cursor_pos):
    "Index of the argument being typed at `cursor_pos`, in the innermost open call."
    toks = []
    g = tokenize.generate_tokens(io.StringIO(code[:cursor_pos]).readline)
    while True:
        try: toks.append(next(g))
        except (tokenize.TokenError, StopIteration): break
    depth, idx = 0, 0
    for t in reversed(toks):
        if t.type != tokenize.OP: continue
        if t.string in ")]}": depth += 1
        elif t.string in "([{":
            if depth == 0: return idx
            depth -= 1
        elif t.string == "," and depth == 0: idx += 1
    return 0


def _sig_dyn(ipy, code, cursor_pos):
    "Signature help from the live object named at the cursor."
    name = token_at_cursor(code, cursor_pos)
    info = ipy._object_find(name)
    if not (info.found and callable(info.obj)): return []
    try: sig = inspect.signature(info.obj)
    except (ValueError, TypeError): return []
    ps = list(sig.parameters.values())
    idx = _param_idx(code, cursor_pos)
    vp = next((i for i, p in enumerate(ps) if p.kind is p.VAR_POSITIONAL), None)
    if vp is not None and idx > vp: idx = vp  # *args takes every positional argument after it
    return [dict(label=f'{name}{sig}', documentation=dict(value=inspect.getdoc(info.obj) or ''), activeParameter=idx,
        parameters=[dict(label=str(p)) for p in ps])]


def _sig_jedi(ipy, code, cursor_pos):
    "Signature help from jedi's static analysis, for calls that the namespace can't resolve, such as to a function defined in the same cell."
    line, col = code.count("\n", 0, cursor_pos) + 1, cursor_pos - code.rfind("\n", 0, cursor_pos) - 1
    sigs = jedi.Interpreter(code, [ipy.user_ns]).get_signatures(line, col) or jedi.Script(code).get_signatures(line, col)
    return [dict(label=s.to_string(), documentation=dict(value=s.docstring()), activeParameter=s.index or 0,
        parameters=[dict(label=p.to_string()) for p in s.params]) for s in sigs]
