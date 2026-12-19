import os
from ..aclient import *
from ..kernel_utils import build_env


async def test_language_services_extensions_and_history(tmp_path):
    (tmp_path/'extmod.py').write_text("def load_ipython_extension(ip): ip.user_ns['EXT_LOADED'] = 'ok'\n")
    env = dict(PYTHONPATH=f'{tmp_path}{os.pathsep}{build_env()["PYTHONPATH"]}')

    async with mini_kernel(extra_env=env) as (_, kc):
        await kc.exec_ok("%load_ext extmod\nassert EXT_LOADED == 'ok'")
        await kc.exec_ok("""def range_ex(
    a: int, # First number
    b: int, # Second number
) -> int:
    'Add two numbers'
    return a + b
probe = 123
d = {'alpha': 1, 'beta': 2}""")

        reply = await kc.cmd.complete(code='rang', cursor_pos=4)
        exp = reply['content']['metadata']['_jupyter_types_experimental']
        texts = [c['text'] for c in exp]
        assert texts.index('range_ex') < texts.index('range') and all('rank' not in c for c in exp)
        assert 'import ' in (await kc.cmd.complete(code='from sys imp', cursor_pos=12))['content']['matches']

        # Dict-key completion preserves replacement span extending past cursor_pos.
        key_code = "d['alxx']"
        key_reply = await kc.cmd.complete(code=key_code, cursor_pos=5)
        assert 'alpha' in key_reply['content']['matches']
        assert key_reply['content']['cursor_start'] == 3 and key_reply['content']['cursor_end'] == 7

        # Signature help includes fastcore docments, camelCase fields, and omits activeParameter on unmatched kwargs.
        reply = await kc.cmd.inspect(code='range_ex(1, ', cursor_pos=12)
        assert reply['content']['found'] and 'Second number' in reply['content']['data']['text/plain']
        sigs = reply['content']['data']['application/json']
        sig = sigs['signatures'][0]
        assert sig['label'] == 'range_ex(a: int, b: int) -> int'
        assert sigs['activeSignature'] == 0 and sigs['activeParameter'] == 1
        assert sig['parameters'][1] == {'label': 'b: int', 'documentation': {'value': 'Second number'}}
        assert sig['documentation']['value'] == 'Add two numbers'

        unmatched = (await kc.cmd.inspect(code='range_ex(bogus=1', cursor_pos=16))['content']['data']['application/json']
        assert 'activeParameter' not in unmatched

        reply = await kc.cmd.inspect(code='no_such_name_xyz', cursor_pos=16)
        assert reply['content']['status'] == 'ok' and not reply['content']['found']

        reply = await kc.cmd.history(hist_access_type='tail', n=1, output=False, raw=True)
        assert 'probe = 123' in reply['content']['history'][-1][2]
        assert (await kc.cmd.is_complete(code='for i in range(2):\n'))['content']['status'] == 'incomplete'
        for code, status in (("print('hello')", 'complete'), ('import = 7q', 'invalid')):
            assert (await kc.cmd.is_complete(code=code))['content']['status'] == status
        for code in ('history_probe = 1', 'history_probe = 2', 'history_probe = 1'): await kc.exec_ok(code)
        unique = await kc.cmd.history(hist_access_type='search', pattern='history_probe*', output=False, raw=True, unique=True)
        assert len(unique['content']['history']) == 2
        limited = await kc.cmd.history(hist_access_type='search', pattern='history_probe*', output=False, raw=True, n=2)
        assert len(limited['content']['history']) == 2
        ranged = await kc.cmd.history(hist_access_type='range', start=1, stop=3, output=False, raw=True)
        assert len(ranged['content']['history']) == 2
