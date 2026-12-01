"""Three-tier routing before retrieval: quick answer, knowledge answer, business action.

Adapted from the stock-research V2 tiered router (quick / standard / deep):
rules first, and when a question could be either, choose the heavier tier.
Asking a reviewed-material question as a quick answer is the costly mistake
(the user gets a generic explanation instead of the institution's rule), so
the quick tier only takes plain concept questions with nothing institutional
in them. No model is called here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

QUICK_MAX_TOKENS = 700

_CONCEPT = re.compile(
    r'什么是|是什么意思|什么意思|是什么(?!时候)|是啥|指什么|怎么理解|如何理解|的含义|的定义|定义是|有什么区别|有何区别|区别是什么|'
    r'解释一下|科普|通俗(?:地)?(?:讲|说)|简述|论述|名词解释|what\s+is|meaning\s+of', re.I)
# Words that point at this institution's own rules, files or data: those need retrieval.
_INSTITUTIONAL = re.compile(
    r'我们|我司|本公司|公司(?:的|内部)|本行|内部|制度|规定|规范|办法|细则|流程|口径|资料|文件|文档|附件|这份|本次|上传|'
    r'条款|第\s*[一二三四五六七八九十\d]+\s*条|周报|月报|报表|模板|系统里|台账|产品编码|SIM\d+', re.I)


def route(query: str, *, attachments: bool = False, business: list | None = None) -> dict:
    """Return {'tier', 'rule', 'reason'}; business is the output of business_catalog.suggest."""
    text = (query or '').strip()
    concept = bool(_CONCEPT.search(text))
    institutional = bool(_INSTITUTIONAL.search(text))
    if concept and not institutional and not attachments:
        return {'tier': 'quick', 'rule': 'concept_question',
                'reason': '一般概念解释，不检索资料、不建议业务工具；回答会标明不代表机构规定。'}
    if concept:
        return {'tier': 'knowledge', 'rule': 'concept_with_institutional_terms',
                'reason': '概念问题但涉及机构资料或附件，按资料问答处理（拿不准时取更稳妥的一档）。'}
    if business:
        return {'tier': 'business', 'rule': 'business_terms',
                'reason': '命中业务工具关键词，回答同时给出可确认运行的工具卡片。'}
    return {'tier': 'knowledge', 'rule': 'default',
            'reason': '默认按资料问答处理；没有命中资料时只作一般解释。'}


def suggestions(query: str, *, attachments: bool = False) -> tuple[dict, list]:
    """Business suggestions as the chat shows them: none for concept questions."""
    from .business_catalog import suggest
    business = suggest(query)
    decision = route(query, attachments=attachments, business=business)
    if decision['rule'] in ('concept_question', 'concept_with_institutional_terms'):
        business = []
    return decision, business


def evaluate() -> dict:
    path = Path(__file__).resolve().parents[1] / 'evals' / 'golden' / 'routing_cases.json'
    cases = json.loads(path.read_text(encoding='utf-8'))['cases']
    rows = []
    for case in cases:
        decision, _ = suggestions(case['query'], attachments=case.get('attachments', False))
        rows.append({'id': case['id'], 'query': case['query'], 'expect': case['expect'], 'got': decision['tier'],
                     'ok': decision['tier'] == case['expect'], 'rule': decision['rule']})
    unsafe = sum(r['got'] == 'quick' and r['expect'] != 'quick' for r in rows)
    return {'name': '分档路由', 'total': len(rows), 'accuracy': sum(r['ok'] for r in rows) / len(rows),
            'unsafe_downgrades': unsafe,
            'over_escalations': sum(r['expect'] == 'quick' and r['got'] != 'quick' for r in rows), 'cases': rows}
