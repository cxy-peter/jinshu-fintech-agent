"""Relational layer: load CSV into a SQL schema with a per-row import report, and recompute benchmarks in SQL.

Adapted from the CS 122B Fabflix project: explicit schema with keys and
indexes, batch import that reports every rejected row instead of silently
dropping it, and queries written as plain SQL. Online it runs on an in-memory
SQLite database per request; nothing is stored. The SQL result is cross-checked
against the Python tool so a disagreement is visible, not hidden.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from jinshu.tools import number

SQL = Path(__file__).resolve().parents[1] / 'sql'
TOLERANCE = Decimal('1e-9')

# file -> (table, [(csv column, db column, kind, required)])
_MAP = {
    'products.csv': ('products', [('产品编码', 'product_code', 'text', True), ('产品全称', 'full_name', 'text', True),
                                  ('投资性质', 'nature', 'text', True), ('运作模式', 'op_mode', 'text', True),
                                  ('风险等级', 'risk_level', 'text', True), ('持有期限', 'holding_term', 'text', True),
                                  ('代销渠道', 'channel', 'text', True), ('币种', 'currency', 'text', True)]),
    'nav.csv': ('nav', [('产品编码', 'product_code', 'text', True), ('净值日期', 'nav_date', 'date', True),
                        ('累计净值', 'cum_nav', 'positive', True)]),
    'weekly_raw.csv': ('weekly_report', [('登记编码', 'reg_code', 'code', True), ('名称', 'name', 'text', True),
                                         ('规模万元', 'scale_wan', 'amount', False), ('区间收益率', 'period_return', 'percent', False),
                                         ('数据日期', 'data_date', 'date', True)]),
}
_KEYS = {'products.csv': ['产品编码'], 'nav.csv': ['产品编码', '净值日期'], 'weekly_raw.csv': ['登记编码', '数据日期']}


def schema() -> str:
    return (SQL / 'schema.sql').read_text(encoding='utf-8')


def benchmark_sql() -> str:
    return (SQL / 'benchmark.sql').read_text(encoding='utf-8')


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(':memory:')
    conn.execute('PRAGMA foreign_keys = ON')
    conn.executescript(schema())
    return conn


def _convert(kind: str, raw):
    text = '' if raw is None else str(raw).strip()
    if kind == 'text':
        if not text:
            raise ValueError('不能为空')
        return text
    if kind == 'code':
        if not text:
            raise ValueError('不能为空')
        return text  # kept as text: leading zeros survive
    if kind == 'date':
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            raise ValueError('日期须为有效的 YYYY-MM-DD') from None
    if kind == 'amount':
        value = number(text)
        return None if value is None else str(value)
    if kind == 'percent':
        value = number(text, True)
        return None if value is None else str(value)
    if kind == 'positive':
        value = number(text)
        if value is None or value <= 0:
            raise ValueError('须为正数')
        return str(value)
    raise ValueError('未知字段类型')


def parse_csv(text: str) -> list[dict]:
    """Lenient parse for the import check: rows with extra cells are kept and reported, not fatal."""
    import csv
    import io
    return list(csv.DictReader(io.StringIO(text.lstrip('\ufeff'))))


def check_rows(file_name: str, rows: list[dict]) -> dict:
    """Validate rows the way the import would; returns accepted rows and every rejection."""
    if file_name not in _MAP:
        columns = sorted({k for r in rows for k in r}) if rows else []
        return {'file': file_name, 'supported': False, 'rows_total': len(rows), 'columns': columns,
                'note': '这个文件只检查表头，逐行规则由对应工具执行。'}
    table, spec = _MAP[file_name]
    header = list(rows[0].keys()) if rows else []
    missing = [col for col, _, _, req in spec if req and col not in header]
    rejected, accepted, seen = [], [], {}
    if missing:
        return {'file': file_name, 'table': table, 'supported': True, 'rows_total': len(rows), 'rows_ok': 0,
                'rows_rejected': len(rows), 'missing_columns': missing,
                'rejections': [{'源行': 1, '字段': '、'.join(missing), '原因': '缺少必需列'}]}
    for index, row in enumerate(rows, 2):
        values, problems = {}, []
        if None in row:
            extra = '、'.join(str(x) for x in row[None])[:60]
            rejected.append({'源行': index, '字段': '整行', '原因': f'列数多于表头（多出：{extra}），含逗号的值请加英文引号'})
            continue
        for col, db, kind, required in spec:
            try:
                value = _convert(kind, row.get(col))
                if required and value is None:
                    raise ValueError('不能为空')
                values[db] = value
            except ValueError as exc:
                problems.append({'源行': index, '字段': col, '原因': str(exc) or '格式不正确'})
        key = tuple(str(row.get(k, '')).strip() for k in _KEYS[file_name])
        if not problems and key in seen:
            problems.append({'源行': index, '字段': '、'.join(_KEYS[file_name]), '原因': f'主键重复（与第 {seen[key]} 行相同）'})
        if problems:
            rejected += problems
        else:
            seen[key] = index
            accepted.append(values | ({'source_row': index} if table == 'weekly_report' else {}))
    bad_rows = len({p['源行'] for p in rejected})
    return {'file': file_name, 'table': table, 'supported': True, 'rows_total': len(rows), 'rows_ok': len(accepted),
            'rows_rejected': bad_rows, 'missing_columns': [], 'rejections': rejected[:200], '_accepted': accepted}


def load(conn: sqlite3.Connection, file_name: str, rows: list[dict]) -> dict:
    report = check_rows(file_name, rows)
    accepted = report.pop('_accepted', [])
    batch = uuid.uuid4().hex
    if report.get('supported'):
        table = report['table']
        for values in accepted:
            columns = ', '.join(values)
            marks = ', '.join('?' for _ in values)  # parameterised; never string-built from input
            conn.execute(f'INSERT INTO {table} ({columns}) VALUES ({marks})', list(values.values()))
        conn.execute('INSERT INTO import_batches VALUES (?, ?, ?, ?, ?, ?)',
                     (batch, file_name, report['rows_total'], report['rows_ok'], report['rows_rejected'],
                      datetime.now(timezone.utc).isoformat()))
        conn.executemany('INSERT INTO import_rejections VALUES (?, ?, ?, ?)',
                         [(batch, r['源行'], r['字段'], r['原因']) for r in report['rejections']])
    report['batch_id'] = batch
    return report


def benchmark(values: dict, sources: dict) -> dict:
    """Recompute the peer benchmark in SQL and compare with the Python tool on the same input."""
    from unified.tools import execute
    conn = connect()
    reports = [load(conn, name, sources[name]) for name in ('products.csv', 'nav.csv')]
    if any(r['rows_rejected'] for r in reports):
        return {'status': 'import_rejected', 'imports': reports, 'sql': benchmark_sql()}
    params = {'target': values['product'], 'start': values['start'], 'end': values['end']}
    cursor = conn.execute(benchmark_sql(), params)
    names = [c[0] for c in cursor.description]
    sql_rows = [dict(zip(names, r)) for r in cursor.fetchall()]
    issues = [{'产品编码': r['产品编码'], '原因': '缺少共同起止日期数据'} for r in sql_rows
              if r['首个净值日'] != params['start'] or r['最后净值日'] != params['end']]
    try:
        python_rows = {r['产品编码']: r for r in execute('wealth_benchmark', values, sources=sources)['result']['rows']}
        python_error = None
    except ValueError as exc:
        python_rows, python_error = {}, str(exc)
    diffs = []
    for r in sql_rows:
        p = python_rows.get(r['产品编码'])
        if not p or r['区间收益率'] is None:
            continue
        for field in ('区间收益率', '最大回撤'):
            delta = abs(Decimal(str(r[field])) - Decimal(p[field]))
            diffs.append({'产品编码': r['产品编码'], '字段': field, 'SQL': r[field], 'Python': p[field], '差': str(delta)})
    max_diff = max((Decimal(d['差']) for d in diffs), default=Decimal(0))
    consistent = not issues and python_error is None and len(python_rows) == len(sql_rows) and max_diff <= TOLERANCE
    return {'status': 'consistent' if consistent else 'needs_review', 'rows': sql_rows, 'issues': issues,
            'python_error': python_error, 'comparison': diffs, 'max_diff': str(max_diff), 'tolerance': str(TOLERANCE),
            'imports': reports, 'sql': benchmark_sql(), 'engine': f'SQLite {sqlite3.sqlite_version}（内存库，请求结束即丢弃）',
            'note': 'SQLite 用浮点计算，与 Python Decimal 结果允许 1e-9 以内的差；MySQL 8 的 DECIMAL 为精确计算。'}
