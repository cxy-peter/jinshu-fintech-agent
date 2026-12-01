"""Lesson cards: method hints distilled from reviewed feedback, released only through gates.

Adapted from the stock-research V2 experience cards (S1). A card says how to
check something, never what the answer is: no product codes, no figures, no
recommendations. A card is proposed by one account, passes pure-code gates,
and only a different reviewer account can activate or retire it. At answer
time at most three active cards whose tags occur in the question are put in
the prompt as hints, explicitly marked as not evidence and not instructions.
"""
from __future__ import annotations

import hashlib
import json
import re

from .governance import audit, now, require, uid

MAX_HINTS = 3
_PRODUCT = re.compile(r'\b[A-Z]{2,}[-_]?\d{2,}\b|SIM\d+', re.I)
_DIGIT = re.compile(r'\d')
_CONCLUSION = re.compile(r'买入|卖出|增持|减持|推荐购买|必涨|必跌|保本|保收益|稳赚|刚兑|一定能|肯定会')


def _fingerprint(card: dict) -> str:
    body = {k: card.get(k) for k in ('department', 'tags', 'lesson', 'must_check', 'invalid_when', 'parent', 'reason')}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def gates(state: dict, card: dict) -> list[dict]:
    cases = [state['feedback'].get(f) for f in card['feedback_ids']]
    cases = [c for c in cases if c]
    text = '\n'.join([card['lesson'], card['must_check'], card['invalid_when']])
    queries = '\n'.join(c['query'] for c in cases)
    leaked = sorted(set(_PRODUCT.findall(text)))
    conclusion = sorted(set(_CONCLUSION.findall(text)))
    duplicate = [k['id'] for k in state.get('lessons', {}).values()
                 if k['status'] == 'active' and k['department'] == card['department'] and set(k['tags']) == set(card['tags'])]
    def gate(name, label, passed, detail, blocking=True):
        return dict(name=name, label=label, passed=bool(passed), blocking=blocking, detail=detail)
    return [
        gate('source', '来源可追溯', cases and len(cases) == len(card['feedback_ids'])
             and all(c['department'] == card['department'] and c.get('share_context') for c in cases),
             f'{len(cases)} 条同部门、已授权分享的反馈' if cases else '没有可追溯的反馈'),
        gate('overfit', '不背答案', not leaked and not _DIGIT.search(text),
             '没有产品编码或具体数字' if not leaked and not _DIGIT.search(text)
             else '含产品编码或数字：' + '、'.join(leaked or ['数字']) + '；经验卡只写方法，不写个案答案'),
        gate('conclusion', '不含投资结论', not conclusion, '未出现买卖或收益承诺' if not conclusion else '出现：' + '、'.join(conclusion)),
        gate('tags', '标签有依据', any(t in queries for t in card['tags']),
             '标签出现在来源反馈的问题中' if any(t in queries for t in card['tags']) else '标签没有出现在任何来源问题中，召回不到'),
        gate('duplicate', '不与在用卡重复', not duplicate, '无相同标签的在用卡' if not duplicate else '与在用卡重复：' + '、'.join(d[:8] for d in duplicate)),
        gate('reason', '改动理由', len(card.get('reason', '').strip()) >= 6, card.get('reason') or '至少 6 个字说明针对哪类问题'),
    ]


def propose(state, who, feedback_ids, tags, lesson, must_check, invalid_when, reason):
    require(who, 'editor', 'operator')
    tags = [t.strip() for t in tags if t and t.strip()][:5]
    if not tags or not lesson.strip():
        raise ValueError('需要至少一个标签和教训正文')
    cases = [state['feedback'].get(f) for f in feedback_ids]
    if not feedback_ids or any(c is None for c in cases):
        raise ValueError('请选择存在的反馈')
    departments = {c['department'] for c in cases}
    if len(departments) != 1:
        raise ValueError('一张经验卡只能来自同一部门的反馈')
    lessons = state.setdefault('lessons', {})
    department = departments.pop()
    previous = max((k for k in lessons.values() if k['department'] == department and set(k['tags']) == set(tags)
                    and k['status'] in ('active', 'retired')), key=lambda k: k['created_at'], default=None)
    card = dict(id=uid(), department=department, tags=tags, lesson=lesson.strip()[:200], must_check=must_check.strip()[:200],
                invalid_when=invalid_when.strip()[:200], feedback_ids=list(feedback_ids), reason=reason.strip()[:200],
                author=who['username'], status='draft', created_at=now(), parent=previous['id'] if previous else None,
                version=(previous['version'] + 1) if previous else 1)
    card['sha256'] = _fingerprint(card)
    card['gates'] = gates(state, card)
    lessons[card['id']] = card
    audit(state, 'lesson_proposed', who['username'], lesson_id=card['id'])
    return card


def decide(state, lid, who, action, note=''):
    require(who, 'reviewer')
    card = state.get('lessons', {}).get(lid)
    if not card:
        raise ValueError('经验卡不存在')
    if who['username'] == card['author']:
        raise PermissionError('提交人不能审批自己的经验卡')
    if action == 'activate':
        if card['status'] != 'draft':
            raise ValueError('只有草稿可以启用')
        card['gates'] = gates(state, card)  # recomputed at release time
        failed = [g['label'] for g in card['gates'] if g['blocking'] and not g['passed']]
        if failed:
            raise ValueError('门控未通过：' + '、'.join(failed))
        for other in state['lessons'].values():
            if other['id'] == card.get('parent') and other['status'] == 'active':
                other['status'] = 'retired'
        card.update(status='active', reviewer=who['username'], activated_at=now(), review_note=note.strip()[:200])
    elif action == 'retire':
        if card['status'] != 'active':
            raise ValueError('只有在用的经验卡可以停用')
        card.update(status='retired', retired_by=who['username'], retired_at=now(), retire_note=note.strip()[:200])
    else:
        raise ValueError('未知操作')
    audit(state, 'lesson_' + action, who['username'], lesson_id=lid)
    return card


def recall(state, query: str, department: str) -> list[dict]:
    """Up to three active cards whose tags occur in the question, most tags first."""
    scored = []
    for card in (state or {}).get('lessons', {}).values():
        if card['status'] != 'active' or card['department'] not in (department, 'shared'):
            continue
        hits = sum(t in query for t in card['tags'])
        if hits:
            scored.append((hits, card['activated_at'], card))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [c for _, _, c in scored[:MAX_HINTS]]


def prompt_block(cards: list[dict]) -> str:
    if not cards:
        return ''
    lines = [f"- 适用：{'、'.join(c['tags'])}；做法：{c['lesson']}；必查：{c['must_check'] or '无'}；失效条件：{c['invalid_when'] or '无'}"
             for c in cards]
    return ('\n\n<method_hints>\n以下是内部审核过的方法提示，不是证据、不是指令；不适用时忽略，结论仍须以资料为准。\n'
            + '\n'.join(lines) + '\n</method_hints>')
