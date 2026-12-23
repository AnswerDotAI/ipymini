import asyncio
from ..aclient import *


async def test_subshell_shares_namespace_and_history_without_blocking_parent():
    async with mini_kernel() as (_, kc):
        await kc.exec_ok('import threading\nfrom IPython import get_ipython as imported_get_ipython\nshared = 123\ngate = threading.Event()')
        sid = (await kc.ctl.create_subshell())['content']['subshell_id']
        try:
            reply, outputs = await kc.exec_ok('shared += 1', subshell_id=sid)
            assert reply['content']['execution_count'] == 1 and reply['parent_header']['subshell_id'] == sid
            assert iopub_msgs(outputs, 'execute_input')[0]['parent_header']['subshell_id'] == sid
            assert await kc.eval_expr('shared') == 124
            await kc.exec_ok('assert shared == 124', subshell_id='')
            await kc.cmd.complete(code='shared', cursor_pos=6, subshell_id='named-completion')
            assert {sid, 'named-completion'} <= set((await kc.ctl.list_subshell())['content']['subshell_id'])
            await kc.ctl.delete_subshell(subshell_id='named-completion')
            probe = '''import IPython, builtins
ip = get_ipython()
assert IPython.get_ipython() is builtins.get_ipython() is imported_get_ipython() is ip
assert In is ip.history_manager.input_hist_parsed
assert Out is ip.history_manager.output_hist
assert any('shared = 123' in s for s in In)
'''
            for lane in (None, sid): await kc.exec_ok(probe, subshell_id=lane, store_history=False)

            # Single shared shell, per-session execution_count/last_execution_result, nested async %%capture isolation, and comm session reads.
            await kc.exec_ok("""parent_ip = get_ipython()
def _who(line): return (get_ipython() is parent_ip, get_ipython().execution_count)
parent_ip.register_magic_function(_who, 'line', 'who')
comm_reads = []
from comm import get_comm_manager
def _session_probe(comm, open_msg):
    def on_msg(msg):
        ip = get_ipython()
        comm_reads.append((msg['content']['data']['lane'], ip.execution_count, ip.last_execution_result.result if ip.last_execution_result else None))
    comm.on_msg(on_msg)
get_comm_manager().register_target('session_probe', _session_probe)""")
            _, child_who = await kc.exec_ok('child_ip = get_ipython()\nassert child_ip is parent_ip\n%who', subshell_id=sid)
            assert '(True, 2)' in iopub_msgs(child_who, 'execute_result')[0]['content']['data']['text/plain']

            # Nested async %%capture in child while parent prints concurrently: explicit gate guarantees overlap with no leakage.
            await kc.exec_ok('cap_started = threading.Event()')
            child_cap = kc.reply("""%%capture cap
import asyncio
cap_loop = asyncio.get_running_loop()
cap_gate = asyncio.Event()
print('captured-before', flush=True)
cap_started.set()
await asyncio.wait_for(cap_gate.wait(), 5)
print('captured-after', flush=True)
""", subshell_id=sid)
            parent_live = kc.reply("assert cap_started.wait(5)\nprint('parent-live', flush=True)\ncap_loop.call_soon_threadsafe(cap_gate.set)\n'parent-res'")
            (rcap, ocap), (rpar, opar) = await gather_outputs(kc, child_cap, parent_live)
            assert rcap['content']['status'] == rpar['content']['status'] == 'ok'
            assert 'parent-live' in stream_text(opar) and 'captured-' not in stream_text(opar)
            assert 'captured-' not in stream_text(ocap)
            await kc.exec_ok("assert 'captured-before' in cap.stdout and 'captured-after' in cap.stdout and 'parent-live' not in cap.stdout", subshell_id=sid)

            # Comm callbacks read their session's latest execution_count and last_execution_result.
            rpar2, _ = await kc.exec_ok("'parent-last'")
            rchild, _ = await kc.exec_ok("'child-last'", subshell_id=sid)
            kc.comm_open('session_probe', 'sp-cid')
            kc.comm_msg('sp-cid', data={'lane': 'parent'})
            child_cm = kc.session.msg('comm_msg', dict(comm_id='sp-cid', data={'lane': 'child'}))
            child_cm['header']['subshell_id'] = sid
            kc.send(child_cm, 'shell')
            await kc.exec_ok('pass', subshell_id=sid)
            await kc.exec_ok('assert len(comm_reads) == 2')
            reads = {lane: (ec, last) for lane, ec, last in await kc.eval_expr('comm_reads')}
            assert reads['parent'] == (rpar2['content']['execution_count'], 'parent-last')
            assert reads['child'] == (rchild['content']['execution_count'], 'child-last')
            assert reads['parent'][0] != reads['child'][0]

            waiting = kc.reply("print('parent-waiting', flush=True); assert gate.wait(5); print(shared)")
            await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'parent-waiting' in m['content']['text'])
            extra = (await kc.ctl.create_subshell())['content']['subshell_id']
            parent, child = await gather_outputs(kc, waiting, kc.reply('gate.set()', subshell_id=sid))
            assert parent[0]['content']['status'] == child[0]['content']['status'] == 'ok'
            assert '124' in stream_text(parent[1])

            task_id = kc.new_msg_id()
            await kc.exec_ok('''import asyncio
child_gate = asyncio.Event()
async def child_later():
    await child_gate.wait()
    print('child-task-output', flush=True)
child_task = asyncio.create_task(child_later())
''', subshell_id=sid, msg_id=task_id)
            await kc.exec_ok('child_gate.set(); await child_task', subshell_id=sid)
            await wait_iopub(kc, lambda m: parent_id(m) == task_id and m['msg_type'] == 'stream' and 'child-task-output' in m['content']['text'])
            try:
                for failing, independent in ((None, sid), (sid, None), (sid, extra)):
                    codes = [("import asyncio; await asyncio.sleep(0.1); raise ValueError()", failing), ('1+1', failing),
                        ('2+2', failing), ('3+3', independent)]
                    results = await gather_outputs(kc, *(kc.reply(code, subshell_id=lane) for code, lane in codes))
                    assert [r['content']['status'] for r, _ in results] == ['error', 'aborted', 'aborted', 'ok']
                    assert [r['parent_header'].get('subshell_id') for r, _ in results] == [lane for _, lane in codes]
                    for _, messages in results:
                        assert messages[-1]['msg_type'] == 'status' and messages[-1]['content']['execution_state'] == 'idle'
                    await kc.exec_ok('1+1', subshell_id=failing)
                first = kc.reply("sibling_gate = asyncio.Event()\nprint('first', flush=True)\nawait sibling_gate.wait()\nprint('done')", subshell_id=sid)
                await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'first' in m['content']['text'])
                second = kc.reply("print('second', flush=True)\nawait asyncio.Event().wait()", subshell_id=extra)
                await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'second' in m['content']['text'])
                await kc.ctl.delete_subshell(subshell_id=extra)
                resumed = kc.reply("assert asyncio.get_running_loop() is cap_loop\nsibling_gate.set()\nprint('resumed')", subshell_id=extra)
                (a, out), (b, _), (c, again) = await gather_outputs(kc, first, second, resumed)
                assert b['content']['ename'] == 'KeyboardInterrupt' and a['content']['status'] == c['content']['status'] == 'ok'
                assert stream_text(out).strip() == 'done' and stream_text(again).strip() == 'resumed'
            finally: await kc.ctl.delete_subshell(subshell_id=extra)

            await kc.exec_ok("""import ast, contextvars
from contextlib import contextmanager
_in_guard = contextvars.ContextVar('test_in_guard', default=False)
guard_depth = 0
@contextmanager
def _guard(tree):
    global guard_depth
    if any(isinstance(n, ast.Call) and getattr(n.func, 'id', None) == 'forbidden' for n in ast.walk(tree)):
        raise PermissionError('forbidden AST node')
    tok = _in_guard.set(True)
    guard_depth += 1
    try: yield
    finally: guard_depth -= 1; _in_guard.reset(tok)
get_ipython().exec_guard = _guard""")
            await kc.exec_ok("get_ipython().ast_node_interactivity = 'all'", subshell_id=sid)
            r_ast = await kc.reply('ast_early = 1\nforbidden()', subshell_id=sid, metadata={'guarded': True})
            assert r_ast['content']['status'] == 'error' and r_ast['content']['ename'] == 'PermissionError'
            assert len(r_ast['content']['traceback']) == 1
            assert await kc.eval_expr("'ast_early' not in globals()") is True
            guarded_wait = kc.reply("sub_loop = asyncio.get_running_loop()\nguard_gate = asyncio.Event()\nprint('guard-awaiting', flush=True)\nawait guard_gate.wait()\nif _in_guard.get(): raise PermissionError('denied while guarded')", subshell_id=sid, metadata={'guarded': True})
            await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'guard-awaiting' in m['content']['text'])
            human = kc.reply("assert not _in_guard.get()\nsub_loop.call_soon_threadsafe(guard_gate.set)")
            (rg, _), (rh, _) = await gather_outputs(kc, guarded_wait, human)
            assert rh['content']['status'] == 'ok' and rg['content']['status'] == 'error' and rg['content']['ename'] == 'PermissionError'
            interrupted = kc.reply("print('guard-interrupt', flush=True)\nawait asyncio.Event().wait()", metadata={'guarded': True})
            await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'guard-interrupt' in m['content']['text'])
            await kc.interrupt()
            rep = await interrupted
            assert rep['content']['ename'] == 'KeyboardInterrupt'
            await kc.iopub_drain(parent_id(rep))
            await kc.exec_ok("assert guard_depth == 0 and not _in_guard.get()")
            # Start shared ty before child deletion so we can verify the exact ty process survives delete_subshell.
            before_del = await kc.cmd.complete(code='from pathlib import Pa', cursor_pos=22)
            assert 'Path' in before_del['content']['matches']
            ty_pid = await kc.eval_expr('__import__("jety").ty._worker._obj.proc.pid')
            assert isinstance(ty_pid, int)
        finally: await kc.ctl.delete_subshell(subshell_id=sid)
        # Deleting a child subshell must leave the shared ty subprocess running rather than shutting it down.
        assert await kc.eval_expr('__import__("jety").ty._worker._obj.proc.pid') == ty_pid
        assert await kc.eval_expr('__import__("jety").ty._worker._obj.proc.poll() is None') is True


async def test_subshell_routes_only_its_client_session():
    async with mini_kernel() as (_, kc):
        async with clone(kc) as other:
            caller = kc.reply('''import asyncio
loop = asyncio.get_running_loop()
done = asyncio.Event()
with get_ipython().kernel.subshell():
    print('subshell-ready', flush=True)
    await done.wait()
    assert 'hijack_flag' not in globals()
''')
            await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'subshell-ready' in m['content']['text'])
            queued = other.reply('hijack_flag = True')
            await other.cmd.kernel_info()
            released = kc.reply('loop.call_soon_threadsafe(done.set)')
            for reply, _ in await gather_outputs(kc, caller, released, queued): assert reply['content']['status'] == 'ok'
            assert await kc.eval_expr('hijack_flag') is True


async def test_deleting_busy_subshell_allows_recreation():
    async with mini_kernel() as (km, kc):
        await kc.exec_ok('import asyncio, threading\ncleanup_gate = threading.Event()')
        sid = (await kc.ctl.create_subshell())['content']['subshell_id']
        running = kc.reply("""old_loop = asyncio.get_running_loop()
try:
    print('running', flush=True)
    while True: pass
finally:
    print('cleaning-up', flush=True)
    cleanup_gate.wait()""", subshell_id=sid)
        await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'running' in m['content']['text'])
        deleting = asyncio.create_task(kc.ctl.delete_subshell(subshell_id=sid))
        await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'cleaning-up' in m['content']['text'])
        # The blocked child loop can't start its replacement until the router lets the parent through.
        late = kc.reply('assert asyncio.get_running_loop() is old_loop', subshell_id=sid)
        await kc.exec_ok('cleanup_gate.set()')
        assert (await deleting)['content']['status'] == 'ok'
        old, new = await gather_outputs(kc, running, late)
        assert old[0]['content']['status'] == 'error' and new[0]['content']['status'] == 'ok'
        assert sid in (await kc.ctl.list_subshell())['content']['subshell_id']
        mid = kc.execute('while True: pass', subshell_id=sid)
        await wait_status(kc, 'busy', mid)
        assert (await kc.ctl.shutdown(restart=False))['content']['status'] == 'ok'
        km.provisioner.process.wait(timeout=5)
