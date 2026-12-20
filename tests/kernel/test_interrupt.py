import os, signal, pytest
from ..aclient import *
from ..kernel_utils import assert_pid_gone, kernel_pid


async def _interrupted(kc, cell):
    reply = await cell
    assert reply['content']['ename'] == 'KeyboardInterrupt'
    outputs = await kc.iopub_drain(parent_id(reply))
    assert iopub_msgs(outputs, 'error')[0]['content']['ename'] == 'KeyboardInterrupt'
    assert outputs[-1]['msg_type'] == 'status' and outputs[-1]['content']['execution_state'] == 'idle'


# Adapted from IPython/tests/test_process.py and test_magic.py (BSD-3-Clause).
@pytest.mark.skipif(os.name == 'nt', reason='POSIX shell commands and process IDs')
async def test_command_streams_before_interrupt(tmp_path):
    async with mini_kernel(cwd=tmp_path, extra_env={'SHELL': '/bin/sh'}) as (_, kc):
        for i, prefix in enumerate(('!', '%%bash\n')):
            pid_file = tmp_path/f'child_{i}.pid'
            cell = kc.reply(prefix + f'echo $$ > {pid_file.name}; printf .; exec sleep 30')
            try:
                await wait_iopub(kc, lambda m: m['msg_type']=='stream' and m['content']['text']=='.',
                    timeout=2, err='No partial output before subprocess exit')
            finally:
                await kc.interrupt()
                await _interrupted(kc, cell)
                assert_pid_gone(int(pid_file.read_text()))
                await kc.exec_ok('41+1')


@pytest.mark.skipif(os.name == 'nt', reason='POSIX process groups')
async def test_pipeline_subshell_isolation():
    async with mini_kernel() as (km, kc):
        async def start(script, sid=None):
            call = kc.reply('%%bash\n' + script, subshell_id=sid)
            msg = await wait_iopub(kc, lambda m: m['msg_type'] == 'stream')
            return call, int(msg['content']['text'])

        parent, pid = await start('echo $$; exec sleep 30')
        # The pipeline's producer ignores SIGINT and outlives its shell unless the whole group is killed.
        child, producer = await start("""sh -c 'trap "" INT TERM; echo $$; exec sleep 30' | cat""", 'pipeline')
        assert (await kc.ctl.delete_subshell(subshell_id='pipeline'))['content']['status'] == 'ok'
        await _interrupted(kc, child)
        assert_pid_gone(producer)
        os.kill(pid, 0)
        await kc.interrupt()
        await _interrupted(kc, parent)
        assert_pid_gone(pid)


@pytest.mark.slow
async def test_interrupts_stop_user_code_and_allow_recovery():
    async with mini_kernel() as (km, kc):
        cases = [('import time; time.sleep(30)', 'manager'), ('import asyncio; await asyncio.Event().wait()', 'signal'),
            ('import asyncio; await asyncio.Event().wait()', 'signal'), ('while True: pass', 'control')]
        for code, route in cases:
            mid = kc.new_msg_id()
            cell = kc.reply(code, msg_id=mid)
            await wait_status(kc, 'busy', mid)
            if route == 'signal': os.kill(kernel_pid(km), signal.SIGINT)
            elif route == 'manager': await km.interrupt_kernel()
            else: await kc.interrupt()
            await _interrupted(kc, cell)
            await kc.exec_ok('41+1')

        sid = (await kc.ctl.create_subshell())['content']['subshell_id']
        try:
            parent = kc.reply('import asyncio; await asyncio.Event().wait()')
            child = kc.reply("import time; print('child-sleeping', flush=True); time.sleep(0.7)", subshell_id=sid)
            await wait_iopub(kc, lambda m: m['msg_type'] == 'stream' and 'child-sleeping' in m['content']['text'])
            await kc.interrupt()
            for reply, outputs in await gather_outputs(kc, parent, child):
                assert reply['content']['ename'] == 'KeyboardInterrupt'
                assert outputs[-1]['msg_type'] == 'status' and outputs[-1]['content']['execution_state'] == 'idle'
        finally: await kc.ctl.delete_subshell(subshell_id=sid)

        cell = kc.reply('''import time
print('looping', flush=True)
try:
    while True: time.sleep(1)
except KeyboardInterrupt: print('survived', flush=True)
while True: time.sleep(1)
''')
        def printed(text): return lambda m: m['msg_type'] == 'stream' and text in m['content']['text']
        await wait_iopub(kc, printed('looping'))
        await kc.interrupt()
        await wait_iopub(kc, printed('survived'))
        await kc.interrupt()
        await _interrupted(kc, cell)

        await kc.exec_ok('get_ipython().input_transformers_cleanup.append(lambda lines: time.sleep(0.5) or lines)')
        mid = kc.new_msg_id()
        cell = kc.reply('while True: pass', msg_id=mid)
        await wait_status(kc, 'busy', mid)
        await kc.interrupt()
        await _interrupted(kc, cell)

        # Async kernel operations (`ops.py`), formatted display, and error formatting stay interruptible.
        await kc.exec_ok("""get_ipython().input_transformers_cleanup.pop()
class _SlowRepr:
    def __repr__(self):
        print('repr-ready', flush=True)
        time.sleep(30)
        return 'slow'
class _SlowErr(Exception):
    def __str__(self):
        print('err-ready', flush=True)
        time.sleep(30)
        return 'slow'
async def _slow_async_op():
    await asyncio.sleep(0)
    print('op-ready', flush=True)
    time.sleep(30)
def _raise_slow_err(): raise _SlowErr()""")
        for marker, req in [
            ('repr-ready', lambda: kc.reply('_SlowRepr()')),
            ('op-ready', lambda: kc.reply('', store_history=False, metadata={'call': {'name': '_slow_async_op', 'args': {}}})),
            ('err-ready', lambda: kc.reply('raise _SlowErr()')),
            ('err-ready', lambda: kc.reply('', store_history=False, metadata={'call': {'name': '_raise_slow_err', 'args': {}}})),
            ('err-ready', lambda: kc.reply('', store_history=False, metadata={'eval': ['_raise_slow_err()']})),
        ]:
            cell = req()
            await wait_iopub(kc, printed(marker))
            await kc.interrupt()
            await _interrupted(kc, cell)
        await kc.exec_ok('41+1')
