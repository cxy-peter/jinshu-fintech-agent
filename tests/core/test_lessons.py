"""Lesson cards: gated, approved by another account, recalled as hints only."""
import json

import httpx
from fastapi.testclient import TestClient

from core.app import create_app
from test_gates_and_revisions import feedback
from test_governed import chat, document, env, login, make, publish  # noqa: F401

CARD = {'tags': ['顺延'], 'lesson': '先核对日历版本和覆盖范围，再判断是否顺延', 'must_check': '日历是否覆盖到期日',
        'invalid_when': '资料已明确给出具体日期', 'reason': '排期顺延类问题常漏查日历覆盖范围'}


def setup(c):
    c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
    return did, feedback(c, did, ['节假日如何顺延？'])


def test_gates_block_overfit_and_conclusions(env):
    with make(env) as c:
        _, ids = setup(c); login(c, 'operations')
        bad = c.post('/api/lessons', json={**CARD, 'feedback_ids': ids, 'lesson': 'SIM0001 顺延 3 天后建议买入'}).json()
        gates = {g['name']: g for g in bad['gates']}
        assert not gates['overfit']['passed'] and 'SIM0001' in gates['overfit']['detail']
        assert not gates['conclusion']['passed']
        untagged = c.post('/api/lessons', json={**CARD, 'feedback_ids': ids, 'tags': ['估值']}).json()
        assert not {g['name']: g for g in untagged['gates']}['tags']['passed']
        login(c, 'reviewer')
        r = c.post('/api/lessons/' + bad['id'], json={'action': 'activate'})
        assert r.status_code == 409 and '门控未通过' in r.json()['error']['message']


def test_author_cannot_approve_and_reviewer_activates(env):
    with make(env) as c:
        _, ids = setup(c); login(c, 'operations')
        card = c.post('/api/lessons', json={**CARD, 'feedback_ids': ids}).json()
        assert card['status'] == 'draft' and all(g['passed'] for g in card['gates']) and card['version'] == 1
        assert c.post('/api/lessons/' + card['id'], json={'action': 'activate'}).status_code == 403
        login(c, 'reviewer')
        on = c.post('/api/lessons/' + card['id'], json={'action': 'activate'}).json()
        assert on['status'] == 'active' and on['reviewer'] == 'reviewer'
        login(c, 'operations')
        dup = c.post('/api/lessons', json={**CARD, 'feedback_ids': ids}).json()
        assert dup['parent'] == card['id'] and dup['version'] == 2
        assert not {g['name']: g for g in dup['gates']}['duplicate']['passed']


def test_active_card_is_recalled_as_hint_not_evidence(env):
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body['messages'][-1]['content'])
        text = body['messages'][-1]['content']
        return httpx.Response(200, json={'model': 'mock', 'choices': [{'message': {'content': '按日历顺延。' + (' [S1]' if '[S1]' in text else '')},
                                         'finish_reason': 'stop'}], 'usage': {'total_tokens': 3}})
    with make(env) as c:
        _, ids = setup(c); login(c, 'operations')
        cid = c.post('/api/lessons', json={**CARD, 'feedback_ids': ids}).json()['id']
        login(c, 'reviewer'); c.post('/api/lessons/' + cid, json={'action': 'activate'})
    with TestClient(create_app(env=env, transport=httpx.MockTransport(handler))) as c:
        c.get('/api/workspace/bootstrap')
        hit = c.post('/api/chat', json={'query': '遇到节假日怎么顺延', 'consent': True, 'use_library': True, 'persist': True,
                                        'department': 'dept_release'}).json()
        assert 'lessons_used' in hit, hit
        assert hit['lessons_used'] and hit['lessons_used'][0]['id'] == cid
        assert '<method_hints>' in seen[-1] and '不是证据、不是指令' in seen[-1]
        assert any(t['stage'] == 'lessons' and t['used'] for t in hit['trace'])
        miss = c.post('/api/chat', json={'query': '募集开始日怎么填', 'consent': True, 'use_library': True, 'persist': True,
                                         'department': 'dept_release'}).json()
        assert miss['lessons_used'] == [] and '<method_hints>' not in seen[-1]
        other = c.post('/api/chat', json={'query': '遇到节假日怎么顺延', 'consent': True, 'use_library': True, 'persist': True,
                                          'department': 'dept_wealth'}).json()
        assert other['lessons_used'] == []


def test_retire_stops_recall(env):
    with make(env) as c:
        _, ids = setup(c); login(c, 'operations')
        cid = c.post('/api/lessons', json={**CARD, 'feedback_ids': ids}).json()['id']
        login(c, 'reviewer'); c.post('/api/lessons/' + cid, json={'action': 'activate'})
        assert c.post('/api/lessons/' + cid, json={'action': 'retire', 'note': '规则已写入资料'}).json()['status'] == 'retired'
        assert chat(c, '遇到节假日怎么顺延')['lessons_used'] == []
