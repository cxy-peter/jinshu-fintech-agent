"""SQL layer: schema loads, imports report every rejected row, SQL benchmark agrees with Python."""
import json
import sqlite3

import httpx
from fastapi.testclient import TestClient

from core import sqlstore
from core.app import create_app
from core.evals import EVALS

KEY = 'test-only-not-a-real-provider-key'


def client(env=None):
    def forbidden(request):
        raise AssertionError('model must not be called')
    return TestClient(create_app(env=env or {'DEEPSEEK_API_KEY': KEY}, transport=httpx.MockTransport(forbidden)))


def golden():
    return json.loads((EVALS / 'golden' / 'compute_cases.json').read_text(encoding='utf-8'))['cases'][0]


def test_schema_has_keys_and_foreign_keys():
    conn = sqlstore.connect()
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {'products', 'nav', 'weekly_report', 'import_batches', 'import_rejections'} <= tables
    conn.execute("INSERT INTO products VALUES ('A','a','x','x','x','x','x','x')")
    try:
        conn.execute("INSERT INTO nav VALUES ('NOPE','2026-01-05','1')")
        raise AssertionError('foreign key should reject unknown product')
    except sqlite3.IntegrityError:
        pass


def test_sql_matches_hand_computed_golden():
    case = golden()
    result = sqlstore.benchmark(case['values'], case['sources'])
    assert result['status'] == 'consistent'
    rows = {r['产品编码']: r for r in result['rows']}
    assert set(rows) == {'A', 'B', 'C'}  # D differs in risk level
    assert abs(rows['A']['区间收益率'] - 0.01) < 1e-12 and abs(rows['A']['最大回撤'] - 0.05) < 1e-12
    assert abs(rows['C']['区间收益率'] + 0.02) < 1e-12


def test_sql_flags_missing_end_date():
    case = golden()
    result = sqlstore.benchmark({**case['values'], 'end': '2026-01-09'}, case['sources'])
    assert result['status'] == 'needs_review' and result['issues'] and result['python_error']


def test_import_report_lists_every_problem_and_keeps_leading_zeros():
    rows = [{'登记编码': '000123', '名称': '甲', '规模万元': '1,234.50', '区间收益率': '1.25%', '数据日期': '2026-08-30'},
            {'登记编码': '000123', '名称': '甲', '规模万元': '1', '区间收益率': '1%', '数据日期': '2026-08-30'},
            {'登记编码': '', '名称': '乙', '规模万元': '12,34', '区间收益率': 'abc', '数据日期': '2026-13-01'}]
    conn = sqlstore.connect()
    report = sqlstore.load(conn, 'weekly_raw.csv', rows)
    assert report['rows_ok'] == 1 and report['rows_rejected'] == 2
    reasons = {(r['源行'], r['字段']): r['原因'] for r in report['rejections']}
    assert '主键重复' in reasons[(3, '登记编码、数据日期')]
    assert reasons[(4, '数据日期')] == '日期须为有效的 YYYY-MM-DD' and (4, '规模万元') in reasons
    assert conn.execute('SELECT reg_code FROM weekly_report').fetchone()[0] == '000123'
    assert conn.execute('SELECT rows_rejected FROM import_batches').fetchone()[0] == 2
    assert conn.execute('SELECT COUNT(*) FROM import_rejections').fetchone()[0] == len(report['rejections'])


def test_missing_required_column():
    report = sqlstore.check_rows('nav.csv', [{'产品编码': 'A', '净值日期': '2026-01-05'}])
    assert report['missing_columns'] == ['累计净值'] and report['rows_ok'] == 0


def test_sql_endpoints():
    with client() as c:
        assert 'CREATE TABLE IF NOT EXISTS nav' in c.get('/api/sql/schema').json()['schema']
        d = c.post('/api/sql/benchmark', json={'values': {'product': 'SIM0001', 'start': '2026-06-01', 'end': '2026-08-30'},
                                               'data_mode': 'synthetic'}).json()
        assert d['status'] == 'consistent' and len(d['rows']) == 6 and not d['model_called']
        r = c.post('/api/import/check', json={'tool': 'weekly_report', 'documents': [
            {'title': 'weekly_raw.csv', 'text': '登记编码,名称,规模万元,区间收益率,数据日期\n000001,甲,1,1%,2026-08-30\n000001,甲,1,1%,2026-08-30\n'}]}).json()
        assert r['reports'][0]['rows_rejected'] == 1 and r['absent_files'] == []
        r = c.post('/api/import/check', json={'tool': 'wealth_benchmark', 'documents': [{'title': 'nav.csv', 'text': '产品编码,净值日期\nA,2026-01-01\n'}]}).json()
        assert r['absent_files'] == ['products.csv'] and r['reports'][0]['missing_columns'] == ['累计净值']


def test_sql_endpoint_requires_access_code():
    with client({'DEEPSEEK_API_KEY': KEY, 'JINSHU_ACCESS_CODE': 'correct-access-code'}) as c:
        assert c.post('/api/sql/benchmark', json={'values': {}, 'data_mode': 'synthetic'}).status_code == 401
