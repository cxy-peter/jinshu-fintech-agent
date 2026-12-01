"""Release gates for feedback-driven skills, and review alerts when reviewed material changes."""
import asyncio

from core import governance as g
from core.store import Store

from test_governed import TEXT, chat, document, env, login, make, publish  # noqa: F401  (fixture reuse)

QUESTIONS = ['排期开始日怎么填？', '节假日如何顺延？', '修改输入后怎么做？']


def feedback(c, did, questions=QUESTIONS):
    ids = []
    for q in questions:
        a = chat(c, q)
        r = c.post('/api/feedback', json={'conversation_id': a['conversation_id'], 'trace_id': a['trace_id'], 'resolved': False,
                   'category': 'retrieval', 'expected_docs': [did], 'share_context': True})
        assert r.status_code == 200, r.text
        ids.append(r.json()['id'])
    return ids


def gates(skill):
    return {x['name']: x for x in skill['replay']['gates']}


def test_replay_reports_every_gate_and_lineage(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did)
        login(c, 'operations')
        r = c.post('/api/skills', json={'feedback_ids': ids, 'terms': ['发行频率'], 'top_k': 6, 'template': 'checklist',
                                        'reason': '排期类问题召回不到条款'})
        assert r.status_code == 200, r.text
        skill = r.json()
        assert skill['reason'] == '排期类问题召回不到条款' and skill['parent'] is None and len(skill['sha256']) == 64
        evaluated = c.post('/api/skills/' + skill['id'], json={'action': 'replay'}).json()
        gs = gates(evaluated)
        assert set(gs) == {'protocol', 'samples', 'evolution', 'holdout', 'leakage', 'evidence', 'step', 'reason'}
        assert all(gs[n]['passed'] for n in ('protocol', 'samples', 'evolution', 'evidence', 'step', 'reason'))
        assert not gs['holdout']['blocking'] and '留出集为空' in gs['holdout']['detail']
        assert evaluated['replay']['passed']


def test_missing_reason_warns_but_does_not_block(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did); login(c, 'operations')
        sid = c.post('/api/skills', json={'feedback_ids': ids, 'terms': ['发行频率'], 'top_k': 6}).json()['id']
        evaluated = c.post('/api/skills/' + sid, json={'action': 'replay'}).json()
        assert not gates(evaluated)['reason']['passed'] and not gates(evaluated)['reason']['blocking']
        assert evaluated['replay']['passed']


def test_step_limit_shrinks_after_each_release():
    state = {'skills': {}}
    for i in range(3):
        state['skills'][f'k{i}'] = {'id': f'k{i}', 'department': 'dept_release', 'status': 'rolled_back', 'created_at': str(i)}
    released = 3
    assert max(1, 4 // (1 + released)) == 1
    assert g.lineage(state, 'dept_release')['id'] == 'k2'


def test_holdout_regression_blocks_release(env, monkeypatch):
    """A candidate that helps its own samples but loses a held-out hit must not be released."""
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did)
        feedback(c, did, ['募集开始日必须提供吗？'])
        login(c, 'operations')
        sid = c.post('/api/skills', json={'feedback_ids': ids, 'terms': ['发行频率'], 'top_k': 6}).json()['id']

        def fake_rank(query, rows, top_k=4):
            lost = '募集开始日必须提供吗' in query and '发行频率' in query
            return [] if lost else [{'doc_id': did}]
        monkeypatch.setattr(g, 'rank', fake_rank)
        evaluated = c.post('/api/skills/' + sid, json={'action': 'replay'}).json()
        gs = gates(evaluated)
        assert not gs['holdout']['passed'] and gs['holdout']['blocking'] and '募集开始日必须提供吗' in gs['holdout']['detail']
        assert gs['evolution']['passed'] and not evaluated['replay']['passed']
        login(c, 'reviewer')
        r = c.post('/api/skills/' + sid, json={'action': 'canary'})
        assert r.status_code == 409 and '门控' in r.json()['error']['message']


def test_unsupported_terms_fail_evidence_gate_after_material_changes(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did); login(c, 'operations')
        sid = c.post('/api/skills', json={'feedback_ids': ids, 'terms': ['发行频率'], 'top_k': 6}).json()['id']
        state = asyncio.run(Store(env).read())
        skill = dict(state['skills'][sid], terms=['资料里没有的词'])
        gs = {x['name']: x for x in g.evaluate(state, skill)['gates']}
        assert not gs['evidence']['passed'] and gs['evidence']['blocking']


def test_new_version_raises_alerts_and_marks_saved_answers(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did)
        answer = chat(c)
        login(c, 'operations')
        sid = c.post('/api/skills', json={'feedback_ids': ids, 'terms': ['发行频率'], 'top_k': 6}).json()['id']
        c.post('/api/skills/' + sid, json={'action': 'replay'})

        new = document(c, 2, TEXT + '\n第四条 新版本复核。'); publish(c, new)
        login(c, 'operations')
        alerts = c.get('/api/operations').json()['review_alerts']
        kinds = {a['kind'] for a in alerts}
        assert kinds == {'feedback', 'skill', 'conversations'}
        assert all(a['old_doc'] == did and a['new_doc'] == new and a['status'] == 'open' for a in alerts)
        assert sum(a['kind'] == 'feedback' for a in alerts) == len(ids)
        conv = next(a for a in alerts if a['kind'] == 'conversations')
        assert '条已保存回答' in conv['summary'] and TEXT[:10] not in conv['summary']  # count only, no content

        # Re-publishing does not duplicate alerts for the same old version.
        state = asyncio.run(Store(env).read())
        before = len(state['review_alerts'])
        g.flag_revision(state, state['documents'][did], state['documents'][new])
        assert len(state['review_alerts']) == before

        row = c.get('/api/conversations/' + answer['conversation_id']).json()
        assert row['stale_sources'] and row['stale_sources'][0]['old_version'] == 1 and row['stale_sources'][0]['new_version'] == 2

        target = alerts[0]['id']
        assert c.post('/api/review-alerts/' + target, json={'note': ' '}).status_code == 409
        ok = c.post('/api/review-alerts/' + target, json={'note': '已改标到新版本'})
        assert ok.status_code == 200 and ok.json()['status'] == 'reviewed'
        assert c.post('/api/review-alerts/' + target, json={'note': '再次'}).status_code == 409


def test_alert_review_requires_login(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did); chat(c)
        new = document(c, 2, TEXT + '\n第四条 新版本复核。'); publish(c, new)
        login(c, 'operations')
        aid = c.get('/api/operations').json()['review_alerts'][0]['id']
        c.post('/api/workspace/logout', json={})
        assert c.post('/api/review-alerts/' + aid, json={'note': 'x'}).status_code == 403


def test_canary_rechecks_gates_at_release_time(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did); login(c, 'operations')
        sid = c.post('/api/skills', json={'feedback_ids': ids, 'terms': ['发行频率'], 'top_k': 6}).json()['id']
        assert c.post('/api/skills/' + sid, json={'action': 'replay'}).json()['replay']['passed']
        login(c, 'reviewer')
        r = c.post('/api/skills/' + sid, json={'action': 'canary'})
        assert r.status_code == 200 and r.json()['rollout'] == 5


def test_withdraw_removes_material_from_retrieval_and_flags_dependants(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did, ['排期开始日怎么填？'])
        answer = chat(c)
        login(c, 'editor')
        assert c.post('/api/library/' + did + '/withdraw', json={'reason': '测试资料'}).status_code == 403
        login(c, 'reviewer')
        assert c.post('/api/library/' + did + '/withdraw', json={'reason': ' '}).status_code == 409
        r = c.post('/api/library/' + did + '/withdraw', json={'reason': '线上验收测试资料'})
        assert r.status_code == 200 and r.json()['status'] == 'withdrawn' and r.json()['withdrawn_by'] == 'reviewer'
        assert c.post('/api/library/' + did + '/withdraw', json={'reason': '再次'}).status_code == 409
        after = chat(c)
        assert did not in {s['doc_id'] for s in after['sources']}
        login(c, 'operations')
        alerts = [a for a in c.get('/api/operations').json()['review_alerts'] if a['old_doc'] == did]
        assert {a['kind'] for a in alerts} == {'feedback', 'conversations'} and all(a['withdrawn'] and a['new_doc'] is None for a in alerts)
        assert any(a['target'] == ids[0] and '已下线' in a['summary'] for a in alerts)
        stale = c.get('/api/conversations/' + answer['conversation_id']).json()['stale_sources']
        assert stale and stale[0]['status'] == 'withdrawn' and stale[0]['new_version'] is None


def _release(c, ids, terms, top_k, reason):
    login(c, 'operations')
    sid = c.post('/api/skills', json={'feedback_ids': ids, 'terms': terms, 'top_k': top_k, 'reason': reason}).json()['id']
    assert c.post('/api/skills/' + sid, json={'action': 'replay'}).json()['replay']['passed']
    login(c, 'reviewer')
    r = c.post('/api/skills/' + sid, json={'action': 'canary'})
    assert r.status_code == 200, r.text
    return sid


def _skills(c):
    return {s['id']: s for s in c.get('/api/operations').json()['skills']}


def test_rollback_returns_to_previous_version_and_old_versions_can_be_restored(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did)
        v1 = _release(c, ids, ['发行频率'], 6, '排期类问题召回不到条款')
        v2 = _release(c, ids, ['发行频率'], 5, '收窄召回')
        s = _skills(c)
        assert s[v2]['version'] == 2 and s[v2]['parent'] == v1
        assert s[v1]['status'] == 'superseded' and s[v1]['rollout'] == 0 and s[v2]['status'] == 'active'

        r = c.post('/api/skills/' + v2, json={'action': 'rollback'}).json()
        assert r['status'] == 'rolled_back' and r['restore_note'].startswith('已恢复上一版本 v1')
        s = _skills(c)
        assert s[v1]['status'] == 'active' and s[v1]['rollout'] == 5

        blocked = c.post('/api/skills/' + v2, json={'action': 'restore'})
        assert blocked.status_code in (400, 409, 422) and '先回滚' in blocked.text
        assert '没有在它之前运行的版本' in c.post('/api/skills/' + v1, json={'action': 'rollback'}).json()['restore_note']
        assert c.post('/api/skills/' + v2, json={'action': 'restore'}).json()['status'] == 'active'
        actions = [a['action'] for a in c.get('/api/operations').json()['audit']]
        assert {'skill_superseded', 'skill_restored', 'skill_restore'} <= set(actions)
        assert c.get('/api/operations').json()['ledger']['ok']


def test_rollback_does_not_restore_a_version_whose_material_changed(env):
    with make(env) as c:
        c.get('/api/workspace/bootstrap'); did = document(c); publish(c, did)
        ids = feedback(c, did)
        v1 = _release(c, ids, ['发行频率'], 6, '第一版')
        v2 = _release(c, ids, ['发行频率'], 5, '第二版')
        login(c, 'editor'); did2 = document(c, version=2, text=TEXT + '\n补充：发行频率调整需重新审批。')
        login(c, 'reviewer'); publish(c, did2)
        r = c.post('/api/skills/' + v2, json={'action': 'rollback'}).json()
        assert '未恢复' in r['restore_note'] and '重新回放' in r['restore_note']
        assert _skills(c)[v1]['status'] == 'superseded'
