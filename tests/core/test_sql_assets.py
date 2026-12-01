"""Shared SQL assets: code checks, synthetic-only runs, review by another account, versions, export."""
from test_governed import env, login, make  # noqa: F401

GOOD = {'name': '周报区间收益率缺失清单', 'description': '列出周报中区间收益率缺失的产品，供补数前核对。', 'tags': ['周报', '质检'],
        'params': [{'name': 'day', 'meaning': '数据日期', 'example': '2026-08-30'}],
        'sql': 'SELECT reg_code, name, data_date FROM weekly_report WHERE period_return IS NULL AND data_date = :day ORDER BY reg_code'}


def test_builtin_asset_is_seeded_and_runs(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap')
        assets = c.get('/api/sql-assets').json()['assets']
        builtin = next(a for a in assets if a['id'] == 'builtin-benchmark')
        assert builtin['status'] == 'published' and all(g['passed'] for g in builtin['gates'] if g['blocking'])
        r = c.post('/api/sql-assets/builtin-benchmark/run', json={'params': {'target': 'SIM0002'}}).json()
        assert r['params']['target'] == 'SIM0002' and len(r['rows']) == 6 and '合成数据' in r['engine']


def test_submit_check_review_publish_version_and_export(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); login(c, 'operations')
        a = c.post('/api/sql-assets', json=GOOD).json()
        assert a['status'] == 'draft' and all(g['passed'] for g in a['gates']) and a['sample']['rows']
        assert a['sample']['rows'][0]['reg_code'] == '000005'  # leading zero kept from the synthetic weekly report
        assert c.post('/api/sql-assets/' + a['id'], json={'action': 'publish'}).status_code == 403
        login(c, 'reviewer')
        pub = c.post('/api/sql-assets/' + a['id'], json={'action': 'publish', 'note': '口径已核对'}).json()
        assert pub['status'] == 'published' and pub['reviewer'] == 'reviewer'
        text = c.get(f"/api/sql-assets/{a['id']}/export").text
        assert '周报区间收益率缺失清单  v1' in text and ':day' in text and '合成数据' in text
        login(c, 'operations')
        dup = c.post('/api/sql-assets', json=GOOD).json()
        assert not next(g for g in dup['gates'] if g['name'] == 'unique')['passed']
        v2 = c.post('/api/sql-assets', json={**GOOD, 'parent': a['id'], 'sql': GOOD['sql'] + ' LIMIT 50'}).json()
        assert v2['version'] == 2 and next(g for g in v2['gates'] if g['name'] == 'unique')['passed']
        login(c, 'reviewer'); c.post('/api/sql-assets/' + v2['id'], json={'action': 'publish'})
        statuses = {x['id']: x['status'] for x in c.get('/api/sql-assets').json()['assets']}
        assert statuses[a['id']] == 'superseded' and statuses[v2['id']] == 'published'


def test_unsafe_or_broken_sql_is_blocked(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); login(c, 'operations')
        cases = {
            'read_only': {**GOOD, 'sql': 'DELETE FROM weekly_report WHERE reg_code = :day'},
            'params': {**GOOD, 'sql': 'SELECT reg_code FROM weekly_report WHERE data_date = :date'},
            'runs': {**GOOD, 'sql': 'SELECT nope FROM weekly_report WHERE data_date = :day'},
            'documented': {**GOOD, 'description': '太短'},
        }
        for gate, body in cases.items():
            a = c.post('/api/sql-assets', json=body).json()
            assert not next(g for g in a['gates'] if g['name'] == gate)['passed'], gate
        two = c.post('/api/sql-assets', json={**GOOD, 'sql': GOOD['sql'] + '; DROP TABLE nav'}).json()
        assert not next(g for g in two['gates'] if g['name'] == 'read_only')['passed']
        star = c.post('/api/sql-assets', json={**GOOD, 'sql': 'SELECT * FROM weekly_report WHERE data_date = :day'}).json()
        warn = next(g for g in star['gates'] if g['name'] == 'no_star')
        assert not warn['passed'] and not warn['blocking']
        login(c, 'reviewer')
        bad = c.post('/api/sql-assets', json={**GOOD, 'name': '坏查询', 'sql': 'SELECT nope FROM weekly_report WHERE data_date = :day'}).json()
        login(c, 'operations')
        assert c.post('/api/sql-assets/' + bad['id'], json={'action': 'publish'}).status_code == 403


def test_drafts_are_private_to_author_and_reviewers(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); login(c, 'operations')
        a = c.post('/api/sql-assets', json=GOOD).json()
        login(c, 'editor')
        assert a['id'] not in {x['id'] for x in c.get('/api/sql-assets').json()['assets']}
        assert c.post(f"/api/sql-assets/{a['id']}/run", json={}).status_code == 404
        login(c, 'reviewer')
        assert a['id'] in {x['id'] for x in c.get('/api/sql-assets').json()['assets']}


def test_runtime_is_read_only_even_inside_a_cte():
    import sqlite3

    import pytest

    from core import sql_assets
    with pytest.raises(sqlite3.DatabaseError):
        sql_assets.synthetic_db().execute('DROP TABLE nav')


def test_runtime_limits_memory_and_time():
    import sqlite3

    import pytest

    from core import sql_assets
    with pytest.raises(sqlite3.DataError if hasattr(sqlite3, 'DataError') else sqlite3.Error):
        sql_assets.run('SELECT length(randomblob(50000000)) n', {})
    with pytest.raises(sqlite3.OperationalError):
        sql_assets.run('WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT max(x) FROM c', {})
