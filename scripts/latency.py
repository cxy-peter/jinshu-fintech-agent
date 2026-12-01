"""P50 / P95 timing for the endpoints that do not call a model.

Local (in-process, no network):   python scripts/latency.py --n 50
Deployed site:                    python scripts/latency.py --url https://jinshu-workbench.vercel.app --n 20
With an access code set on the server, pass it in JINSHU_ACCESS_CODE (never on the command line).

Model calls are excluded on purpose: their latency is the provider's, and running
them in a loop costs money. Cold starts on serverless show up as the max, not P50.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CASES = [
    ('status', 'GET', '/api/status', None),
    ('templates', 'GET', '/api/templates', None),
    ('suggest', 'GET', '/api/suggest?kind=product&q=SIM0O01', None),
    ('sql_asset_run', 'POST', '/api/sql-assets/builtin-benchmark/run', {'params': {'target': 'SIM0001'}}),
    ('tool_issuance', 'POST', '/api/business-actions/run',
     {'tool': 'issuance', 'data_mode': 'cn_calendar', 'values': {'start': '2026-06-01', 'term_days': 90, 'frequency_days': 14, 'count': 3}}),
    ('tool_benchmark', 'POST', '/api/business-actions/run',
     {'tool': 'wealth_benchmark', 'data_mode': 'synthetic', 'values': {'product': 'SIM0001', 'start': '2026-06-01', 'end': '2026-08-30'}}),
    ('mcp_tools_list', 'POST', '/mcp', {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}),
]


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    k = (len(ordered) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def client(url: str | None):
    if url:
        import httpx
        headers = {'Origin': url.rstrip('/')}
        if os.getenv('JINSHU_ACCESS_CODE'):
            headers['Authorization'] = 'Bearer ' + os.environ['JINSHU_ACCESS_CODE']
        return httpx.Client(base_url=url.rstrip('/'), headers=headers, timeout=30), 'deployed: ' + url
    from fastapi.testclient import TestClient

    from core.app import create_app
    data = tempfile.mkdtemp(prefix='jinshu-latency-')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('DEEPSEEK_', 'JINSHU_ACCESS_'))}
    env.update(JINSHU_DATA_DIR=data, JINSHU_SEMANTIC='0')
    # Rate limits are per minute; a fast clock keeps them from turning the loop into 429s.
    # This measures handler time only, which is the point of the local run.
    c = TestClient(create_app(env=env, clock=lambda: time.monotonic() * 100_000))
    c.__enter__()
    return c, 'in-process (no network, file store)'


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument('--url')
    ap.add_argument('--n', type=int, default=30)
    ap.add_argument('--out')
    a = ap.parse_args(argv)
    c, where = client(a.url)
    c.get('/api/sql-assets')  # seeds the built-in SQL asset
    rows = []
    for name, method, path, body in CASES:
        times, failures, limited = [], 0, 0
        for i in range(a.n + 2):
            start = time.perf_counter()
            r = c.request(method, path, json=body) if body is not None else c.request(method, path)
            ms = (time.perf_counter() - start) * 1000
            if i < 2:
                continue  # warm-up
            if r.status_code == 429:
                limited += 1
                continue  # rejected before the handler ran; not a timing sample
            if r.status_code >= 400:
                failures += 1
            times.append(ms)
        samples = len(times)
        if not times:
            times = [float('nan')]
        rows.append({'endpoint': name, 'n': samples, 'p50_ms': round(percentile(times, .5), 1),
                     'p95_ms': round(percentile(times, .95), 1), 'max_ms': round(max(times), 1),
                     'mean_ms': round(statistics.mean(times), 1), 'errors': failures, 'rate_limited': limited})
    report = {'target': where, 'requests_per_endpoint': a.n, 'model_calls': 0, 'results': rows}
    width = max(len(r['endpoint']) for r in rows)
    print(where)
    print(f"{'endpoint':<{width}}  {'P50':>8}  {'P95':>8}  {'max':>8}  errors  429")
    for r in rows:
        print(f"{r['endpoint']:<{width}}  {r['p50_ms']:>6.1f}ms  {r['p95_ms']:>6.1f}ms  {r['max_ms']:>6.1f}ms  {r['errors']:>6}  {r['rate_limited']:>3}")
    if any(r['rate_limited'] for r in rows):
        print('部分请求被限流（429），线上每个 IP 每分钟最多 30 次工具调用；可减小 --n。')
    if a.out:
        Path(a.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


if __name__ == '__main__':
    report = main()
    sys.exit(1 if any(r['errors'] for r in report['results']) else 0)
