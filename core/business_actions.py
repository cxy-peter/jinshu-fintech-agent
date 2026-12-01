"""Run a business tool that the chat suggested, only after the user confirms.

Flow (adapted from the travel-assistant V2 intent + precondition gate):
suggestion with prefilled values -> user fills missing values and picks a data
source -> this module checks every precondition before running anything ->
deterministic tool -> plain-language summary built by code, not by the model.

Nothing here calls a model, sends a message or changes business state.
"""
from __future__ import annotations

import csv
import io
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from jinshu import tools
from unified.tools import REQUIRED_PARAMS, execute

CALENDAR_TOOLS = {'issuance', 'material_fill'}
_CN_CALENDAR = Path(__file__).parent / 'calendars' / 'cn_2026.json'
_INTEGER_FIELDS = {'term_days', 'frequency_days', 'count', 'threshold', 'decision_stage', 'year'}


class Blocked(ValueError):
    """A precondition failed; carries the items the user still has to provide."""

    def __init__(self, message: str, missing: list[str] | None = None):
        super().__init__(message)
        self.missing = missing or []


def normalize_values(tool: str, values: dict) -> dict:
    """Keep only registered fields and convert digit strings typed in a form."""
    if tool not in REQUIRED_PARAMS:
        raise Blocked('工具未登记。')
    if not isinstance(values, dict):
        raise Blocked('参数需要对象。')
    unknown = set(values) - set(REQUIRED_PARAMS[tool])
    if unknown:
        raise Blocked('含未登记的工具参数：' + '、'.join(sorted(unknown)[:5]))
    out = {}
    for key, value in values.items():
        if isinstance(value, str):
            value = value.strip()
            if value == '':
                continue
            if key in _INTEGER_FIELDS:
                if not value.isdigit():
                    raise Blocked(f'{key} 需要整数。')
                value = int(value)
        out[key] = value
    missing = [k for k in REQUIRED_PARAMS[tool] if out.get(k) in (None, '')]
    if missing:
        raise Blocked('还缺少参数，未执行计算。', missing)
    if tool in CALENDAR_TOOLS and out.get('frequency_days') not in (7, 14):
        raise Blocked('发行周期只支持 7 或 14 天。', ['frequency_days'])
    return out


def _parse_table(title: str, text: str):
    text = text.lstrip('﻿')
    if title.lower().endswith('.json'):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            raise Blocked(f'{title} 不是有效 JSON。') from None
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise Blocked(f'{title} 没有数据行。')
    if any(None in row for row in rows):
        raise Blocked(f'{title} 存在列数多于表头的行，请检查逗号。')
    return rows


def resolve_sources(tool: str, mode: str, documents: list[dict]) -> tuple[dict | None, bool, str]:
    """Return (sources, use_examples, description). Never falls back silently."""
    required = list(tools.FILES[tool])
    if mode == 'synthetic':
        return None, True, '项目合成示例数据（不是你的业务数据）'
    if mode == 'cn_calendar':
        if tool not in CALENDAR_TOOLS:
            raise Blocked('只有发行排期与发行材料可直接使用内置日历。')
        calendar = json.loads(_CN_CALENDAR.read_text(encoding='utf-8'))
        return {'calendar.json': calendar}, False, f'内置 2026 中国节假日日历（{calendar.get("version")}）'
    if mode == 'documents':
        by_name = {}
        for doc in documents or []:
            title = str(doc.get('title', '')).strip()
            if title.lower() in {r.lower() for r in required}:
                by_name[title.lower()] = doc
        missing = [r for r in required if r.lower() not in by_name]
        if missing:
            raise Blocked('本次参考资料里缺少需要的数据文件（按文件名匹配），未执行计算。', missing)
        sources = {r: _parse_table(r, by_name[r.lower()]['text']) for r in required}
        return sources, False, '本次参考资料：' + '、'.join(required)
    raise Blocked('请选择数据来源。')


def _pct(value) -> str:
    try:
        return f'{Decimal(str(value)) * 100:.2f}%'
    except (InvalidOperation, ValueError, TypeError):
        return '缺失'


def summarize(tool: str, result: dict) -> list[str]:
    """Plain-language lines computed from tool output. No model involved."""
    body = result.get('result') or {}
    rows = body.get('rows') or []
    lines: list[str] = []
    if tool in CALENDAR_TOOLS:
        for row in rows:
            lines.append(f'第{row.get("批次")}期：募集结束 {row.get("募集结束日")}，成立 {row.get("成立日")}'
                         f'{"（顺延）" if row.get("顺延") else ""}，到期 {row.get("到期日")}，实际 {row.get("实际自然日")} 天')
        if body.get('product_name') and tool == 'material_fill':
            lines.insert(0, f'产品名称：{body["product_name"]}')
    elif tool == 'wealth_benchmark':
        lines.append(f'可比样本 {len(rows)} 只。')
        for row in rows[:5]:
            lines.append(f'{row.get("产品编码")}：区间收益率 {_pct(row.get("区间收益率"))}，最大回撤 {_pct(row.get("最大回撤"))}')
        stats = body.get('summary') or {}
        if stats:
            lines.append(f'样本收益中位数 {_pct(stats.get("样本收益中位数"))}；'
                         f'严格低于目标的样本比例 {_pct(stats.get("严格低于目标的样本比例"))}')
    elif tool == 'weekly_report':
        missing = sum(1 for r in rows if r.get('区间收益率') in (None, ''))
        lines.append(f'清洗后 {len(rows)} 行，区间收益率缺失 {missing} 行（缺失不按零计）。')
    elif tool == 'statements':
        checks = body.get('checks') or {}
        lines.append('三表勾稽' + ('全部通过' if body.get('passed') else '未全部通过') + '：'
                     + '，'.join(f'{k}差额 {v}' for k, v in checks.items()))
    elif tool == 'onboarding':
        ready = [r.get('field') for r in rows if r.get('available_now')]
        later = [r.get('field') for r in rows if not r.get('available_now')]
        lines.append(f'当前节点可用字段 {len(ready)} 个：{"、".join(map(str, ready[:8]))}')
        if later:
            lines.append(f'尚未采集、不可使用 {len(later)} 个：{"、".join(map(str, later[:8]))}')
    elif tool == 'kep':
        counts: dict[str, int] = {}
        for row in rows:
            counts[row.get('status', 'unknown')] = counts.get(row.get('status', 'unknown'), 0) + 1
        lines.append('匹配结果：' + '，'.join(f'{k} {v} 件' for k, v in counts.items()))
    elif tool == 'strategy':
        cand = body.get('candidate') or {}
        lines.append(f'候选：{cand.get("feature")} {cand.get("operator")} {cand.get("threshold")}'
                     f'（事件 {cand.get("event")}），状态 {cand.get("status")}，需审批')
    for issue in (body.get('issues') or [])[:4]:
        if isinstance(issue, dict):
            lines.append('提示：' + '；'.join(f'{k} {v}' for k, v in issue.items())[:160])
    return lines[:12]


def check_product(code: str, sources: dict | None) -> None:
    """Stop before computing when the product code is not in the product table, with close matches."""
    from .suggest import did_you_mean
    from .templates import load_csv
    rows = sources['products.csv'] if sources else load_csv('products.csv')
    codes = [str(r.get('产品编码', '')).strip() for r in rows if isinstance(r, dict)]
    if code in codes:
        return
    near = did_you_mean(code, codes)
    hint = f'是否指 {"、".join(near)}？' if near else '请核对编码。'
    raise Blocked(f'产品编码 {code} 不在产品表中，未执行计算。{hint}', ['product'])


def run(tool: str, values: dict, mode: str, documents: list[dict]) -> dict:
    clean = normalize_values(tool, values)
    sources, use_examples, data_label = resolve_sources(tool, mode, documents)
    if tool == 'wealth_benchmark':
        check_product(clean['product'], sources)
    result = execute(tool, clean, examples=use_examples, sources=sources)
    return {'tool': tool, 'values': clean, 'data_source': data_label,
            'summary': summarize(tool, result), 'tool_result': result,
            'sources': sources, 'use_examples': use_examples,
            'model_called': False, 'business_action_executed': False,
            'needs_human_review': True}
