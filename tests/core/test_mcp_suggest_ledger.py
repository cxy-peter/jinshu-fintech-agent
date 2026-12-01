"""MCP read-only endpoint, autocomplete / did-you-mean, and the hash-chained audit ledger."""
from fastapi.testclient import TestClient

from core import governance as g
from core.app import create_app
from core.suggest import did_you_mean, distance, rank
from test_governed import env, login, make  # noqa: F401


def rpc(c, method, params=None, rid=1):
    return c.post('/mcp', json={'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params or {}}).json()


def test_mcp_lists_eight_read_only_tools_and_calls_on_synthetic_data(env):
    with make(env) as c:
        init = rpc(c, 'initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
        assert init['result']['serverInfo']['name'] == 'jinshu-business-tools'
        assert c.post('/mcp', json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}).status_code == 202
        tools = rpc(c, 'tools/list')['result']['tools']
        assert len(tools) == 8 and all(t['annotations']['readOnlyHint'] for t in tools)
        bench = next(t for t in tools if t['name'] == 'wealth_benchmark')
        assert bench['inputSchema']['required'] == ['product', 'start', 'end']
        r = rpc(c, 'tools/call', {'name': 'issuance', 'arguments': {'start': '2026-06-01', 'term_days': 90, 'frequency_days': 14, 'count': 3, 'data_mode': 'cn_calendar'}})['result']
        assert not r['isError'] and r['structuredContent']['model_called'] is False and '日历' in r['content'][0]['text']
        miss = rpc(c, 'tools/call', {'name': 'wealth_benchmark', 'arguments': {'product': 'SIM0O01', 'start': '2026-06-01', 'end': '2026-08-30'}})['result']
        assert miss['isError'] and 'SIM0001' in miss['content'][0]['text']
        assert rpc(c, 'tools/call', {'name': 'issuance', 'arguments': {'data_mode': 'documents'}})['error']['code'] == -32602
        assert rpc(c, 'tools/call', {'name': 'send_email', 'arguments': {}})['error']['code'] == -32602
        assert rpc(c, 'resources/list')['error']['code'] == -32601
        batch = c.post('/mcp', json=[{'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]).json()
        assert [x['id'] for x in batch] == [1, 2]


def test_mcp_requires_access_code_when_configured(env):
    e = dict(env, JINSHU_ACCESS_CODE='a-long-access-code-123')
    with TestClient(create_app(env=e)) as c:
        assert c.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}).status_code == 401
        ok = c.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, headers={'Authorization': 'Bearer a-long-access-code-123'})
        assert ok.json()['result'] == {}


def test_suggest_ranks_and_never_replaces():
    items = [{'value': 'SIM0001', 'label': '模拟稳健一号', 'kind': 'product'}, {'value': 'SIM0010', 'label': '模拟进取', 'kind': 'product'}]
    assert distance('SIM0O01', 'SIM0001') == 1
    assert rank('SIM0O01', items)[0] | {} == items[0] | {'match': 'fuzzy'}
    assert rank('稳健', items)[0]['value'] == 'SIM0001' and rank('稳健', items)[0]['match'] == 'contains'
    assert rank('sim0001', items)[0]['match'] == 'exact'
    assert did_you_mean('SIM0O01', ['SIM0001', 'SIM0002', 'XYZ']) [0] == 'SIM0001'
    assert did_you_mean('完全无关', ['SIM0001']) == []


def test_suggest_endpoint_and_benchmark_did_you_mean(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap')
        items = c.get('/api/suggest', params={'q': 'SIM0O01', 'kind': 'product'}).json()['items']
        assert items and items[0]['value'] == 'SIM0001' and items[0]['match'] == 'fuzzy'
        r = c.post('/api/business-actions/run', json={'tool': 'wealth_benchmark', 'data_mode': 'synthetic',
                                                     'values': {'product': 'SIM0O01', 'start': '2026-06-01', 'end': '2026-08-30'}})
        assert r.status_code == 422 and '是否指 SIM0001' in r.json()['error']['message'] and r.json()['error']['missing'] == ['product']
        c.get('/api/sql-assets')  # seeds the built-in asset
        assert c.get('/api/suggest', params={'q': '同口径', 'kind': 'sql'}).json()['items'][0]['value'] == '同口径产品区间收益与最大回撤'


def test_ledger_detects_edit_and_delete():
    state = {'audit': []}
    for i in range(5):
        g.audit(state, 'act', 'u', n=i)
    assert g.verify_ledger(state)['ok'] and g.verify_ledger(state)['checked'] == 5
    edited = {'audit': [dict(e) for e in state['audit']]}
    edited['audit'][2]['actor'] = 'someone-else'
    assert not g.verify_ledger(edited)['ok'] and g.verify_ledger(edited)['broken_at'] == state['audit'][2]['id']
    removed = {'audit': state['audit'][:2] + state['audit'][3:]}
    assert not g.verify_ledger(removed)['ok']


def test_ledger_trims_with_anchor_and_tolerates_legacy_entries():
    state = {'audit': [{'id': 'old', 'at': 'x', 'action': 'legacy', 'actor': 'u'}]}
    for i in range(g.AUDIT_KEEP + 10):
        g.audit(state, 'act', 'u', n=i)
    v = g.verify_ledger(state)
    assert v['ok'] and v['checked'] == g.AUDIT_KEEP and v['trimmed'] == 11 and len(state['audit']) == g.AUDIT_KEEP
    legacy = {'audit': [{'id': 'old', 'at': 'x', 'action': 'legacy', 'actor': 'u'}]}
    g.audit(legacy, 'act', 'u')
    v = g.verify_ledger(legacy)
    assert v['ok'] and v['legacy'] == 1 and v['checked'] == 1


def test_latency_script_runs_without_model_calls(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    spec = importlib.util.spec_from_file_location('latency', Path(__file__).resolve().parents[2] / 'scripts' / 'latency.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    report = mod.main(['--n', '3', '--out', str(tmp_path / 'l.json')])
    assert report['model_calls'] == 0 and all(r['errors'] == 0 and r['n'] == 3 for r in report['results'])
    assert mod.percentile([1, 2, 3, 4], .5) == 2.5
