"""Offline evaluation: hand-made golden cases for tools, intent/parameter extraction and number checks.

Adapted from the stock-research V2 golden sets. Expected values are written by
hand (see each case's ``why``), never copied back from tool output. The intent
hold-out set was written before any evaluation run and must not be used to tune
rules; when rules change because of it, it has to be replaced.

Usage:  python -m core.evals            -> prints a table, writes evals/report.json
        python -m core.evals --json     -> prints the JSON report only
"""
from __future__ import annotations

import argparse
import json
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVALS = ROOT / 'evals'


def _load(rel: str) -> list[dict]:
    return json.loads((EVALS / rel).read_text(encoding='utf-8'))['cases']


def _same(actual, expected) -> bool:
    """Exact comparison; numbers compare by Decimal value so '0.0100' == '0.01'."""
    if isinstance(expected, bool) or expected is None:
        return actual == expected
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        return actual == expected
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(_same(a, e) for a, e in zip(actual, expected))
    try:
        e = Decimal(str(expected))
        a = Decimal(str(actual))
        if '.' in str(expected) and len(str(expected).split('.')[1]) >= 9:
            return abs(a - e) < Decimal('1e-9')  # long repeating fractions written to 12 places
        return a == e
    except (InvalidOperation, ValueError, TypeError):
        return str(actual) == str(expected)


def _diff(actual: dict, expected: dict, where: str) -> list[str]:
    return [f'{where}.{k}: 期望 {v!r}，实际 {actual.get(k)!r}' for k, v in expected.items() if not _same(actual.get(k), v)]


def compute() -> dict:
    from unified.tools import execute
    rows = []
    for case in _load('golden/compute_cases.json'):
        problems: list[str] = []
        try:
            result = execute(case['tool'], case['values'], sources=case['sources'])['result']
            if 'expect_error' in case:
                problems.append(f"应报错“{case['expect_error']}”，实际正常返回")
            else:
                exp = case['expect']
                got_rows = result.get('rows') or []
                if isinstance(exp.get('rows'), dict):  # keyed by product code
                    by_code = {r['产品编码']: r for r in got_rows}
                    for code, fields in exp['rows'].items():
                        problems += _diff(by_code.get(code, {}), fields, code)
                elif 'rows' in exp:
                    if len(got_rows) != len(exp['rows']):
                        problems.append(f"行数：期望 {len(exp['rows'])}，实际 {len(got_rows)}")
                    for i, (g, e) in enumerate(zip(got_rows, exp['rows'])):
                        problems += _diff(g, e, f'第{i + 1}行')
                if 'row_count' in exp and len(got_rows) != exp['row_count']:
                    problems.append(f"可比样本数：期望 {exp['row_count']}，实际 {len(got_rows)}")
                if 'summary' in exp:
                    problems += _diff(result.get('summary') or {}, exp['summary'], 'summary')
                if 'checks' in exp:
                    problems += _diff(result.get('checks') or {}, exp['checks'], 'checks')
                for key in ('passed', 'status', 'missing_fields'):
                    if key in exp and not _same(result.get(key), exp[key]):
                        problems.append(f'{key}: 期望 {exp[key]!r}，实际 {result.get(key)!r}')
                if 'issues' in exp:
                    got = result.get('issues') or []
                    for e in exp['issues']:
                        if not any(all(_same(g.get(k), v) for k, v in e.items()) for g in got):
                            problems.append(f'缺少问题项 {e}')
        except ValueError as exc:
            if 'expect_error' not in case:
                problems.append(f'意外报错：{exc}')
            elif case['expect_error'] not in str(exc):
                problems.append(f"报错内容不符：期望含“{case['expect_error']}”，实际“{exc}”")
        rows.append({'id': case['id'], 'tool': case['tool'], 'passed': not problems, 'problems': problems})
    passed = sum(r['passed'] for r in rows)
    return {'name': '工具计算金标', 'total': len(rows), 'passed': passed, 'rate': passed / len(rows), 'cases': rows}


def _intent(rel: str, title: str) -> dict:
    from .routing import suggestions as chat_suggestions
    rows = []
    for case in _load(rel):
        start = time.perf_counter()
        _, suggestions = chat_suggestions(case['query'])  # what the chat actually shows, after routing
        elapsed = (time.perf_counter() - start) * 1000
        top = suggestions[0] if suggestions else None
        tool_ok = (top['tool'] if top else None) == case['expect_tool']
        values = top['values'] if top else {}
        wrong = [k for k, v in case['expect_values'].items() if values.get(k) != v]
        extra = [k for k, v in values.items() if k in case['expect_values'] and values[k] != case['expect_values'][k]]
        rows.append({'id': case['id'], 'query': case['query'], 'expect_tool': case['expect_tool'],
                     'got_tool': top['tool'] if top else None, 'tool_ok': tool_ok,
                     'params_ok': tool_ok and not wrong, 'missing_or_wrong': wrong, 'conflicting': extra,
                     'ms': round(elapsed, 3)})
    n = len(rows)
    negatives = [r for r in rows if r['expect_tool'] is None]
    positives = [r for r in rows if r['expect_tool'] is not None]
    with_params = [r for r in positives if next(c for c in _load(rel) if c['id'] == r['id'])['expect_values']]
    return {'name': title, 'total': n,
            'tool_accuracy': sum(r['tool_ok'] for r in rows) / n,
            'param_exact': (sum(r['params_ok'] for r in with_params) / len(with_params)) if with_params else None,
            'param_cases': len(with_params),
            'false_suggestion_rate': (sum(r['got_tool'] is not None for r in negatives) / len(negatives)) if negatives else None,
            'negative_cases': len(negatives),
            'median_ms': sorted(r['ms'] for r in rows)[n // 2], 'cases': rows}


def numbers() -> dict:
    from .numeric_check import check
    rows = []
    for case in _load('golden/number_cases.json'):
        got = check(case['answer'], case['evidence'])
        weak = [w['figure'] for w in got['weak_only']]
        ok = got['status'] == case['expect_status'] and got['unverified'] == case['expect_unverified'] and weak == case.get('expect_weak', [])
        rows.append({'id': case['id'], 'passed': ok, 'got_status': got['status'], 'got_unverified': got['unverified'],
                     'expect_status': case['expect_status'], 'expect_unverified': case['expect_unverified']})
    passed = sum(r['passed'] for r in rows)
    return {'name': '数字核对金标', 'total': len(rows), 'passed': passed, 'rate': passed / len(rows), 'cases': rows}


def run() -> dict:
    from . import VERSION
    report = {'version': VERSION, 'compute': compute(),
              'intent_dev': _intent('golden/intent_cases.json', '意图与参数·开发集'),
              'intent_holdout': _intent('holdout/intent_holdout_v3.json', '意图与参数·留出集 v3'),
              'numbers': numbers(),
              'scope': '规则与确定性工具的离线评测；不含模型生成质量，样本小，只能说明这些用例上的表现。'}
    try:
        from .routing import evaluate as route_eval
        report['routing'] = route_eval()
    except ImportError:
        pass
    return report


def _pct(x):
    return '—' if x is None else f'{x * 100:.1f}%'


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args()
    report = run()
    (EVALS / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return
    c, n = report['compute'], report['numbers']
    print(f"{c['name']}：{c['passed']}/{c['total']}（{_pct(c['rate'])}）")
    for key in ('intent_dev', 'intent_holdout'):
        r = report[key]
        print(f"{r['name']}：工具识别 {_pct(r['tool_accuracy'])}（{r['total']} 题），参数完全正确 {_pct(r['param_exact'])}（{r['param_cases']} 题），"
              f"非业务问题误建议 {_pct(r['false_suggestion_rate'])}（{r['negative_cases']} 题），耗时中位数 {r['median_ms']} ms")
    print(f"{n['name']}：{n['passed']}/{n['total']}（{_pct(n['rate'])}）")
    if 'routing' in report:
        r = report['routing']
        print(f"{r['name']}：准确率 {_pct(r['accuracy'])}（{r['total']} 题），需要资料或办理的问题判成快答 {r['unsafe_downgrades']} 次")
    for key in ('compute', 'numbers'):
        for case in report[key]['cases']:
            if not case['passed']:
                print('  未通过', case['id'], case.get('problems') or case)
    for key in ('intent_dev', 'intent_holdout'):
        for case in report[key]['cases']:
            if not case['params_ok'] and not (case['tool_ok'] and case['expect_tool'] is None):
                print('  ', key, case['id'], case['query'], '→', case['got_tool'], case['missing_or_wrong'])


if __name__ == '__main__':
    main()
