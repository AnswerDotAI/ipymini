import pytest
from ..aclient import *


async def test_rich_output_and_payloads(tmp_path):
    async with mini_kernel(extra_env={'KERNMINI_IOPUB_QMAX': '1'}) as (_, kc):
        await kc.exec_ok("from IPython.display import display, HTML, clear_output\nget_ipython().ast_node_interactivity = 'all'")
        code = '''from fastcore.basics import FullString, PrettyString
FullString(str(1+1))
class Report:
    def __repr__(self): return FullString('report')
Report()
[Report()]
None
def f(): ...
for i in range(2): i + 10
display(HTML('<b>hello</b>'))
print('out', end='')
PrettyString(str(4-3))'''
        reply, outputs = await kc.exec_ok(code)
        kinds = [m['msg_type'] for m in outputs if m['msg_type'] != 'status']
        assert kinds == ['execute_input', 'execute_result', 'execute_result', 'execute_result', 'display_data', 'stream', 'execute_result']
        results = iopub_msgs(outputs, 'execute_result')
        assert [m['content']['data']['text/plain'] for m in results] == ['2', 'report', '[report]', '1']
        assert [m['content']['metadata'].get('full', False) for m in results] == [True, True, False, False]
        assert all(m['content']['execution_count'] == reply['content']['execution_count'] for m in results)
        assert 'hello' in iopub_msgs(outputs, 'display_data')[0]['content']['data']['text/html']
        assert stream_text(outputs) == 'out'

        await kc.exec_ok('''class _ProseTable:
    full = True
    def _repr_html_(self): return '<table><tr><td>1</td></tr></table>'
class _ProseSub(_ProseTable): pass
class _AmbiguousBool:
    def __bool__(self): raise ValueError('ambiguous truth value')
class _DfLike:
    full = _AmbiguousBool()
    def _repr_html_(self): return '<table><tr><td>df</td></tr></table>'
class _FalsyErr(Exception):
    def __bool__(self): return False
get_ipython().register_metadata(f'{_ProseTable.__module__}.{_ProseTable.__qualname__}', {'text/html': {'prose': True}, 'text/markdown': {'unused': True}})''')
        _, outputs = await kc.exec_ok('_ProseSub()\nHTML("<table><tr><td>layout</td></tr></table>")\n_DfLike()')
        md_sub, md_html, md_df = [m['content']['metadata'] for m in iopub_msgs(outputs, 'execute_result')]
        assert md_sub == {'full': True, 'text/html': {'prose': True}}
        assert 'prose' not in md_html.get('text/html', {})
        assert 'full' not in md_df
        r_falsy, _ = await kc.exec_drain("ue_ran = False\nraise _FalsyErr('nope')", user_expressions={'x': "globals().__setitem__('ue_ran', True)"})
        assert r_falsy['content']['status'] == 'error' and r_falsy['content']['ename'] == '_FalsyErr'
        assert await kc.eval_expr('ue_ran') is False

        reply, outputs = await kc.exec_drain('''class _BadMarkdown(list):
    def _repr_markdown_(self): raise AttributeError('bad markdown')
_BadMarkdown(['demo'])''')
        assert 'demo' in iopub_msgs(outputs, 'execute_result')[0]['content']['data']['text/plain']
        assert iopub_msgs(outputs, 'error')[0]['content']['ename'] == 'AttributeError'
        assert reply['content']['status'] == 'error'

        await kc.exec_ok(f'''from pathlib import Path
from IPython.display import Markdown
p = Path({str(tmp_path/'display.md')!r})
p.write_text('file content')
assert 'literal' in repr(Markdown('literal'))
assert Markdown(str(p)).data == str(p) and Markdown(p).data == str(p)
assert Markdown(filename=p).data == 'file content'
assert Markdown('https://example.invalid').data == 'https://example.invalid'
''')

        _, outputs = await kc.exec_ok("import sys; print('stdout'); print('stderr', file=sys.stderr)")
        assert stream_text(outputs, 'stdout') == 'stdout\n' and stream_text(outputs, 'stderr') == 'stderr\n'
        _, outputs = await kc.exec_ok("import sys; print('a', end=''); print('b', file=sys.stderr, end=''); print('c')")
        assert [(m['content']['name'], m['content']['text']) for m in iopub_msgs(outputs, 'stream')] == [
            ('stdout', 'a'), ('stderr', 'b'), ('stdout', 'c\n')]
        _, outputs = await kc.exec_ok('for i in range(5000): print(i)')
        assert stream_text(outputs) == ''.join(f'{i}\n' for i in range(5000))
        _, outputs = await kc.exec_ok("sys.stdout.write('GHOST')", silent=True)
        assert not any(m['msg_type'] in {'stream', 'execute_result', 'display_data'} for m in outputs)
        _, outputs = await kc.exec_ok("print('next cell')")
        assert 'next cell' in stream_text(outputs) and 'GHOST' not in stream_text(outputs)

        _, outputs = await kc.exec_ok("clear_output(wait=True)\nh = display(FullString('first'), display_id=True)\nh.update(FullString('second'))")
        assert iopub_msgs(outputs, 'clear_output')[0]['content']['wait']
        first = iopub_msgs(outputs, 'display_data')[0]['content']
        second = iopub_msgs(outputs, 'update_display_data')[0]['content']
        assert first['transient']['display_id'] == second['transient']['display_id']
        assert first['metadata']['full'] and second['metadata']['full']
        assert 'second' in second['data']['text/plain']
        code = "display({'text/latex': r'\\frac{1}{2}'}, raw=True, metadata={'foo': 'bar'}, transient={'display_id': 'xyz'})"
        _, outputs = await kc.exec_ok(code)
        content = iopub_msgs(outputs, 'display_data')[0]['content']
        assert content['metadata']['foo'] == 'bar' and content['transient']['display_id'] == 'xyz'
        assert 'text/latex' in content['data']
        _, outputs = await kc.exec_ok("get_ipython().display_pub.publish({'text/plain': 'buffer'}, buffers=[b'bytes'])")
        assert bytes(iopub_msgs(outputs, 'display_data')[0]['buffers'][0]) == b'bytes'

        for code in ("try: 1/0\nexcept: get_ipython().showtraceback()", "get_ipython().run_cell('1/0')"):
            _, outputs = await kc.exec_ok(code)
            assert 'ZeroDivisionError' in stream_text(outputs, 'stderr')

        code = r"""print('bad \udcff')
display({'text/plain': 'bad \udcff'}, raw=True)
print('after')"""
        _, outputs = await kc.exec_ok(code)
        text = stream_text(outputs)
        assert text.startswith('bad \ufffd') and text.endswith('after\n')
        assert 'bad \ufffd' in iopub_msgs(outputs, 'display_data')[0]['content']['data']['text/plain']

        reply, _ = await kc.exec_ok("get_ipython().set_next_input('first')\nget_ipython().set_next_input('second')")
        assert [p['text'] for p in reply['content']['payload'] if p['source'] == 'set_next_input'] == ['second']
        reply, _ = await kc.exec_ok("pm = get_ipython().payload_manager\npm.write_payload({'source': 'one'}, single=False)\npm.write_payload({'source': 'two'}, single=False)")
        assert [p['source'] for p in reply['content']['payload']] == ['one', 'two']
        reply, outputs = await kc.exec_ok('print?')
        assert not any(p['source'] == 'page' for p in reply['content']['payload'])
        displays = iopub_msgs(outputs, 'display_data')
        assert displays and 'print' in displays[0]['content']['data']['text/plain']


@pytest.mark.slow
async def test_inline_figure():
    pytest.importorskip('matplotlib')
    async with mini_kernel() as (_, kc):
        await kc.exec_ok("import sys; assert 'matplotlib' not in sys.modules")
        _, outputs = await kc.exec_ok('from PIL import Image\nImage.new("RGB", (10, 10), "red")')
        assert 'image/png' in iopub_msgs(outputs, 'execute_result')[0]['content']['data']
        _, outputs = await kc.exec_ok('import matplotlib.pyplot as plt\nplt.plot([1, 2, 3], [1, 4, 9])', timeout=20)
        displays = iopub_msgs(outputs, 'display_data')
        assert any('image/png' in m['content']['data'] or 'image/svg+xml' in m['content']['data'] for m in displays)
        sid = (await kc.ctl.create_subshell())['content']['subshell_id']
        await kc.exec_ok('plt.ioff(); pfig = plt.figure()')
        await kc.exec_ok('plt.figure()', subshell_id=sid)
        assert len(await kc.eval_expr('plt.get_fignums()')) == 2
        await kc.ctl.delete_subshell(subshell_id=sid)
        assert await kc.eval_expr('plt.get_fignums()') == [await kc.eval_expr('pfig.number')]
        await kc.exec_ok('plt.close(pfig); plt.ion()')
