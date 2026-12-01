"""Check that numbers in a model answer can be found in what the user supplied.

Adapted from the independent rule verifier in the stock-research V2 project:
the model writes text, code checks every figure against the evidence. Here the
evidence is the retrieved passages, the question, earlier turns and any
business-tool output already shown to the user.

This is a findability check, not a proof that the figure is used correctly.
A figure the model derived itself (a sum, an annualised rate) shows up as
"not found" on purpose: the reader should check it.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

_UNIT_SCALE = {'亿元': Decimal(10) ** 8, '亿': Decimal(10) ** 8, '万元': Decimal(10) ** 4,
               '万': Decimal(10) ** 4, '元': Decimal(1)}
_NUM = re.compile(r'(?<![A-Za-z0-9_.\-/])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)\s*'
                  r'(亿元|万元|亿|万|元|%|％|个百分点|bp|BP|倍|天|个工作日|日)?')
_DATE = re.compile(r'(?<!\d)(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?(?!\d)')
_CITATION = re.compile(r'\[S\d+\]|第\s*\d+\s*(?:页|条|款|项|章|节|期|批|阶段|节点)|[（(]\s*\d+\s*[)）]|^\s*\d+[.、]', re.M)


def _decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(',', ''))
    except InvalidOperation:
        return None


def _half_unit(raw: str) -> Decimal:
    places = len(raw.split('.')[1]) if '.' in raw else 0
    return Decimal(5) * Decimal(10) ** (-(places + 1))


def _dates(text: str) -> tuple[set[str], str]:
    found = set()
    for y, m, d in _DATE.findall(text):
        try:
            found.add(date(int(y), int(m), int(d)).isoformat())
        except ValueError:
            continue
    return found, _DATE.sub(' ', text)


def _figures(text: str) -> list[tuple[str, Decimal, str]]:
    """(raw, value, unit) for numbers worth checking; skips citation markers and bare small integers."""
    text = _CITATION.sub(' ', text)
    out = []
    for raw, unit in _NUM.findall(text):
        value = _decimal(raw)
        if value is None:
            continue
        unit = {'％': '%', 'BP': 'bp'}.get(unit, unit)
        if not unit and '.' not in raw and abs(value) < 100:
            continue  # list numbers, counts like "3 项" — too noisy to flag
        if not unit and '.' not in raw and 1900 <= value <= 2100:
            continue  # bare years
        out.append((raw, value, unit))
    return out


class _Pool:
    def __init__(self, texts: list[str]):
        joined = '\n'.join(t for t in texts if t)
        self.dates, rest = _dates(joined)
        self.raw: list[Decimal] = []
        self.base: list[Decimal] = []
        self.pct: list[Decimal] = []
        for raw, unit in _NUM.findall(rest):
            value = _decimal(raw)
            if value is None:
                continue
            value = abs(value)
            self.raw.append(value)
            if unit in _UNIT_SCALE:
                self.base.append(value * _UNIT_SCALE[unit])
            if unit in ('%', '％'):
                self.pct.append(value)
            elif not unit and value < 1 and '.' in raw:
                self.pct.append(value * 100)  # ratios stored as 0.0064 in tables
        self.pp = [abs(a - b) for i, a in enumerate(self.pct[:200]) for b in self.pct[i + 1:200]]

    def has(self, value: Decimal, unit: str, tol: Decimal) -> bool:
        value = abs(value)
        def near(pool, v=value, t=tol):
            return any(abs(v - x) <= t for x in pool)
        if unit in _UNIT_SCALE:
            return near(self.raw) or near(self.base, value * _UNIT_SCALE[unit], tol * _UNIT_SCALE[unit])
        if unit == '%':
            return near(self.pct) or near(self.raw)
        if unit == '个百分点':
            return near(self.pp) or near(self.pct)
        if unit == 'bp':
            return near(self.pp, value / 100, tol / 100) or near(self.raw)
        return near(self.raw)


LEVELS = {
    'A': '已审核资料或程序计算结果',
    'input': '用户问题或本次对话中已展示的内容',
    'B': '研究参考、本人上传或个人资料（未经审核）',
    'example': '合成示例数据',
}
STRONG = ('A', 'input')


def _split(evidence) -> dict[str, list[str]]:
    """Accept plain strings (treated as level A) or {'text', 'level'} items."""
    out: dict[str, list[str]] = {k: [] for k in LEVELS}
    for item in evidence or []:
        if isinstance(item, str):
            out['A'].append(item)
        elif isinstance(item, dict):
            out[item.get('level') if item.get('level') in LEVELS else 'B'].append(str(item.get('text', '')))
    return out


def check(answer: str, evidence) -> dict:
    """Return status, checked count, figures not found, and figures only backed by weak sources.

    Evidence grading follows the stock-research V2 rule: a figure that appears
    only in unreviewed material or examples is not wrong, but must be traced
    back to reviewed material before it is relied on.
    """
    answer = answer or ''
    split = _split(evidence)
    strong = _Pool(split['A'] + split['input'])
    weak = {level: _Pool(split[level]) for level in ('B', 'example')}
    answer_dates, rest = _dates(answer)
    unverified: list[str] = []
    weak_only: list[dict] = []

    def place(label: str, found_strong: bool, found_weak: dict) -> None:
        if found_strong:
            return
        levels = [k for k, v in found_weak.items() if v]
        if levels:
            if all(w['figure'] != label for w in weak_only):
                weak_only.append({'figure': label, 'levels': levels})
        elif label not in unverified:
            unverified.append(label)

    for d in sorted(answer_dates):
        place(d, d in strong.dates, {k: d in p.dates for k, p in weak.items()})
    figures = _figures(rest)
    for raw, value, unit in figures:
        tol = _half_unit(raw)
        place(raw + unit, strong.has(value, unit, tol), {k: p.has(value, unit, tol) for k, p in weak.items()})
    checked = len(answer_dates) + len(figures)
    if not checked:
        status = 'no_figures'
    elif unverified:
        status = 'some_not_found'
    elif weak_only:
        status = 'only_weak_sources'
    else:
        status = 'all_found'
    return {'status': status, 'checked': checked, 'unverified': unverified[:12], 'weak_only': weak_only[:12],
            'levels': LEVELS, 'method': 'rule_findability_v2_graded', 'model_called': False}
