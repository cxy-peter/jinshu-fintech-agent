"""Shared SQL query assets: write once, review, find and reuse.

The problem this answers: in many teams each analyst keeps private SQL files,
so nobody finds or reuses them, and the same metric is computed five ways.
Here a query is an asset with a purpose, parameters, owner, version and
reviewer. Before review it must pass code checks and run on the synthetic
schema. Business data never comes online: the site stores the SQL text and
metadata only, runs it against synthetic tables, and exports the reviewed SQL
for people to run on their own internal database.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from pathlib import Path

from .governance import audit, now, require, uid

ROOT = Path(__file__).resolve().parents[1]
_WRITE = re.compile(r'\b(insert|update|delete|drop|alter|create|attach|detach|pragma|replace|truncate|grant|revoke|vacuum|reindex)\b', re.I)
_PARAM = re.compile(r'(?<![:\w]):([A-Za-z_]\w{0,30})')
MAX_ROWS = 200


def normalize_sql(sql: str) -> str:
    text = re.sub(r'--[^\n]*', ' ', sql or '')
    text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.S)
    return re.sub(r'\s+', ' ', text).strip().rstrip(';').strip().lower()


def fingerprint(asset: dict) -> str:
    body = '|'.join([asset['name'], normalize_sql(asset['sql']), repr(asset['params']), asset.get('parent') or ''])
    return hashlib.sha256(body.encode()).hexdigest()


_TEMPLATE: sqlite3.Connection | None = None
_TEMPLATE_LOCK = threading.Lock()


def _template() -> sqlite3.Connection:
    # Load the synthetic CSVs once; each run gets a private copy via the backup API.
    global _TEMPLATE
    with _TEMPLATE_LOCK:
        if _TEMPLATE is None:
            from . import sqlstore
            from .templates import load_csv
            conn = sqlite3.connect(':memory:', check_same_thread=False)
            conn.executescript(sqlstore.schema())
            for name in ('products.csv', 'nav.csv', 'weekly_raw.csv'):
                sqlstore.load(conn, name, load_csv(name))
            conn.commit()  # an open write transaction would stall the backup below
            _TEMPLATE = conn
        return _TEMPLATE


def synthetic_db() -> sqlite3.Connection:
    conn = sqlite3.connect(':memory:')
    source = _template()
    with _TEMPLATE_LOCK:
        source.backup(conn)
    def guard(action, *_):
        # Read-only: allow SELECT, reading columns and functions; deny everything else.
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
        return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY
    conn.set_authorizer(guard)
    if hasattr(conn, 'setlimit'):  # Python 3.11+: cap string/blob size so randomblob() cannot exhaust memory
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
    budget = {'steps': 0}
    def stop():
        budget['steps'] += 1
        return 1 if budget['steps'] > 2000 else 0  # roughly 2e7 VM instructions
    conn.set_progress_handler(stop, 10_000)
    return conn


def run(sql: str, params: dict) -> dict:
    conn = synthetic_db()
    try:
        cursor = conn.execute(sql, params)
        columns = [c[0] for c in cursor.description or []]
        rows = [dict(zip(columns, r)) for r in cursor.fetchmany(MAX_ROWS + 1)]
    finally:
        conn.close()
    return {'columns': columns, 'rows': rows[:MAX_ROWS], 'truncated': len(rows) > MAX_ROWS,
            'engine': f'SQLite {sqlite3.sqlite_version} · 合成数据（只读）'}


def checks(state: dict, asset: dict) -> tuple[list[dict], dict | None]:
    sql = asset['sql']
    norm = normalize_sql(sql)
    declared = {p['name'] for p in asset['params']}
    used = set(_PARAM.findall(re.sub(r"'[^']*'", '', sql)))
    single = ';' not in norm
    read_only = norm.startswith(('select', 'with')) and not _WRITE.search(norm)
    duplicate = next((a for a in state.get('sql_assets', {}).values()
                      if a['status'] == 'published' and a['id'] != asset.get('parent')
                      and normalize_sql(a['sql']) == norm), None)
    result, error = None, None
    if single and read_only and declared == used:
        try:
            result = run(sql, {p['name']: p['example'] for p in asset['params']})
        except (sqlite3.Error, ValueError) as exc:
            error = str(exc)[:200]

    def gate(name, label, passed, detail, blocking=True):
        return dict(name=name, label=label, passed=bool(passed), blocking=blocking, detail=detail)
    gates = [
        gate('read_only', '只读单条语句', single and read_only, '只允许一条 SELECT / WITH 查询' if not (single and read_only) else '只读查询'),
        gate('params', '参数化', declared == used,
             '声明的参数与 SQL 中的 :参数 一致' if declared == used else f'声明 {sorted(declared)}，SQL 实际使用 {sorted(used)}'),
        gate('runs', '能在合成库上运行', result is not None,
             f"返回 {len(result['rows'])} 行，列：{'、'.join(result['columns'][:8])}" if result is not None else (error or '未运行（前面的检查未通过）')),
        gate('documented', '说明完整', len(asset['description'].strip()) >= 10 and asset['params'] == [p for p in asset['params'] if p.get('meaning')],
             '有用途说明，每个参数有含义' if len(asset['description'].strip()) >= 10 else '用途说明至少 10 个字，每个参数写清含义'),
        gate('unique', '不与已发布查询重复', duplicate is None, '没有完全相同的已发布查询' if duplicate is None else f"与已发布的“{duplicate['name']}”相同，请直接复用"),
        gate('no_star', '不用 SELECT *', not re.search(r'select\s+\*', norm), '列出所需字段' if not re.search(r'select\s+\*', norm) else '建议列出字段，避免表结构变化后结果悄悄改变', blocking=False),
    ]
    return gates, result


def submit(state, who, name, description, tags, params, sql, parent=None):
    require(who, 'editor', 'operator', 'reviewer')
    assets = state.setdefault('sql_assets', {})
    previous = assets.get(parent) if parent else None
    if parent and not previous:
        raise ValueError('上一版不存在')
    asset = dict(id=uid(), name=name.strip()[:80], description=description.strip()[:500], tags=[t.strip() for t in tags if t.strip()][:8],
                 params=params, sql=sql.strip(), author=who['username'], status='draft', created_at=now(),
                 parent=parent, version=(previous['version'] + 1) if previous else 1, runs=0, exports=0)
    asset['sha256'] = fingerprint(asset)
    asset['gates'], sample = checks(state, asset)
    asset['sample'] = sample and {**sample, 'rows': sample['rows'][:5]}
    assets[asset['id']] = asset
    audit(state, 'sql_asset_submitted', who['username'], asset_id=asset['id'])
    return asset


def decide(state, aid, who, action, note=''):
    require(who, 'reviewer')
    asset = state.get('sql_assets', {}).get(aid)
    if not asset:
        raise ValueError('查询不存在')
    if who['username'] == asset['author']:
        raise PermissionError('提交人不能审核自己的查询')
    if action == 'publish':
        if asset['status'] != 'draft':
            raise ValueError('只有草稿可以发布')
        asset['gates'], _ = checks(state, asset)
        failed = [g['label'] for g in asset['gates'] if g['blocking'] and not g['passed']]
        if failed:
            raise ValueError('检查未通过：' + '、'.join(failed))
        parent = state['sql_assets'].get(asset.get('parent') or '')
        if parent and parent['status'] == 'published':
            parent.update(status='superseded', superseded_by=aid)
        asset.update(status='published', reviewer=who['username'], published_at=now(), review_note=note.strip()[:200])
    elif action == 'retire':
        if asset['status'] != 'published':
            raise ValueError('只有已发布的查询可以停用')
        asset.update(status='retired', retired_by=who['username'], retired_at=now(), retire_note=note.strip()[:200])
    else:
        raise ValueError('未知操作')
    audit(state, 'sql_asset_' + action, who['username'], asset_id=aid)
    return asset


def search(state, who, q='', tag=''):
    rows = []
    for a in state.get('sql_assets', {}).values():
        if a['status'] != 'published' and not (who and a['author'] == who['username']) and not (who and who['role'] == 'reviewer'):
            continue
        hay = ' '.join([a['name'], a['description'], ' '.join(a['tags']), a['sql']]).lower()
        if q and not all(term in hay for term in q.lower().split()):
            continue
        if tag and tag not in a['tags']:
            continue
        rows.append(a)
    order = {'published': 0, 'draft': 1, 'superseded': 2, 'retired': 3}
    return sorted(rows, key=lambda a: (order.get(a['status'], 9), -a.get('runs', 0), a['name']))


def export_text(asset) -> str:
    params = '\n'.join(f"--   :{p['name']}  {p['meaning']}（示例 {p['example']}）" for p in asset['params']) or '--   无'
    return (f"-- {asset['name']}  v{asset['version']}  [{asset['status']}]\n-- 用途：{asset['description']}\n"
            f"-- 作者：{asset['author']}  审核：{asset.get('reviewer') or '未审核'}  指纹：{asset['sha256'][:12]}\n"
            f"-- 参数：\n{params}\n-- 在本机数据库执行；金枢线上只运行合成数据。\n\n{asset['sql'].strip()}\n")


def seed(state) -> bool:
    """The benchmark query ships as the first published asset so the library is not empty."""
    assets = state.setdefault('sql_assets', {})
    if any(a.get('builtin') for a in assets.values()):
        return False
    sql = (ROOT / 'sql' / 'benchmark.sql').read_text(encoding='utf-8')
    asset = dict(id='builtin-benchmark', name='同口径产品区间收益与最大回撤',
                 description='按六项属性筛出与目标产品同口径的产品，在观察区间内计算区间收益率和最大回撤（窗口函数）。',
                 tags=['对标', '净值', '窗口函数'], sql=sql.strip(), author='system', reviewer='system',
                 params=[{'name': 'target', 'meaning': '目标产品编码', 'example': 'SIM0001'},
                         {'name': 'start', 'meaning': '观察起始日', 'example': '2026-06-01'},
                         {'name': 'end', 'meaning': '观察截止日', 'example': '2026-08-30'}],
                 status='published', created_at=now(), published_at=now(), parent=None, version=1, runs=0, exports=0, builtin=True)
    asset['sha256'] = fingerprint(asset)
    asset['gates'], sample = checks({'sql_assets': {}}, asset)
    asset['sample'] = sample and {**sample, 'rows': sample['rows'][:5]}
    assets[asset['id']] = asset
    return True
