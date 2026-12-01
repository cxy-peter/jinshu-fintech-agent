"""Generic import pipeline: rule split, self-test, exceptions for review, verbatim direct answers, model fallback."""
import json

import httpx
from fastapi.testclient import TestClient

from core import ingest, qa_notes
from core.app import create_app
from test_private_library import upload

TERMS = ['开放式理财', '封闭式理财', '业绩比较基准', '净值型产品', '摊余成本法', '市值法', '估值日', '申购', '赎回', '巨额赎回',
         '流动性风险', '信用风险', '利率风险', '久期', '凸性', '杠杆率', '持有期', '最低持有期', '分红', '份额折算', '托管人', '销售机构']


def notes(defs=None, title='第一章 理财基础'):
    defs = defs or {t: f'{t}是本测试资料中的合成定义，用于检验条目切分是否逐字保留原文。第二句说明{t}的适用范围。' for t in TERMS}
    lines = [title, '一、名词解释']
    for i, (t, d) in enumerate(defs.items(), 1):
        lines += [f'{i}.{t}', d, '注意：以上为合成内容。']
    lines += ['二、简答论述', '1.理财产品为什么要净值化', '因为净值化让风险与收益真实反映，避免刚性兑付。', '（1）这一行是答案里的编号，不是新条目']
    return '\n'.join(lines).encode()


def model_answer(content):
    return httpx.Response(200, json={'model': 'mock', 'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}], 'usage': {}})


def test_rules_split_self_test_and_report(tmp_path):
    env = {'JINSHU_DATA_DIR': str(tmp_path), 'JINSHU_SEMANTIC': '0'}
    with TestClient(create_app(env=env)) as c:
        c.get('/api/workspace/bootstrap')
        doc = upload(c, notes(), name='理财笔记.txt')
        rep = doc['ingestion']
        assert rep['method'] == 'rules' and rep['entries'] == len(TERMS) + 1
        assert rep['self_test']['method'] == 'headings_round_trip' and rep['self_test']['accuracy'] == 1.0
        assert doc['review'] == []  # nothing exceptional, nobody is asked to read entries
        detail = c.get(f"/api/private-library/{doc['id']}/ingestion").json()
        assert detail['entries'][-1]['title'] == '理财产品为什么要净值化'


def test_direct_answer_is_verbatim_and_needs_no_model(tmp_path):
    env = {'JINSHU_DATA_DIR': str(tmp_path), 'JINSHU_SEMANTIC': '0', 'DEEPSEEK_API_KEY': 'test-only-not-a-real-provider-key'}

    def forbidden(request):
        raise AssertionError('model must not be called for a named entry')
    with TestClient(create_app(env=env, transport=httpx.MockTransport(forbidden))) as c:
        c.get('/api/workspace/bootstrap')
        doc = upload(c, notes(), name='理财笔记.txt')
        d = c.post('/api/chat', json={'query': '什么是巨额赎回？', 'consent': True, 'use_private_library': True}).json()
        assert d['entry_answer'] and d['model_call']['status'] == 'not_called'
        assert '巨额赎回是本测试资料中的合成定义' in d['answer'] and '第 1 页' in d['answer']
        assert d['quality_gate']['status'] == 'source_verbatim' and d['sources'][0]['entry_title'] == '巨额赎回'
        # numbered lines inside an answer are not new entries
        long = c.post('/api/chat', json={'query': '简述理财产品为什么要净值化', 'consent': True, 'use_private_library': True}).json()
        assert '（1）这一行是答案里的编号' in long['answer']
        # correction goes to the owner's review list and is shown with later answers
        c.post(f"/api/private-library/{doc['id']}/corrections", json={'key': d['sources'][0]['entry_key'], 'title': '巨额赎回', 'note': '应补充比例门槛'})
        again = c.post('/api/chat', json={'query': '什么是巨额赎回？', 'consent': True, 'use_private_library': True}).json()
        assert any('应补充比例门槛' in w for w in again['warnings'])
        review = c.get(f"/api/private-library/{doc['id']}/ingestion").json()['review']
        item = next(r for r in review if r['kind'] == 'correction')
        assert c.post(f"/api/private-library/{doc['id']}/review/{item['id']}", json={'note': ''}).status_code == 409
        assert c.post(f"/api/private-library/{doc['id']}/review/{item['id']}", json={'note': '已核对原书'}).json()['status'] == 'resolved'
        after = c.post('/api/chat', json={'query': '什么是巨额赎回？', 'consent': True, 'use_private_library': True}).json()
        assert not any('应补充比例门槛' in w for w in after['warnings'])


def test_heavy_use_creates_one_spot_check(tmp_path):
    env = {'JINSHU_DATA_DIR': str(tmp_path), 'JINSHU_SEMANTIC': '0', 'DEEPSEEK_API_KEY': 'test-only-not-a-real-provider-key'}
    with TestClient(create_app(env=env)) as c:
        c.get('/api/workspace/bootstrap')
        doc = upload(c, notes(), name='理财笔记.txt')
        for _ in range(ingest.SAMPLE_AFTER_HITS + 2):
            c.post('/api/chat', json={'query': '什么是久期', 'consent': True, 'use_private_library': True})
        review = c.get(f"/api/private-library/{doc['id']}/ingestion").json()['review']
        assert [r['kind'] for r in review] == ['sample']


def test_conflicting_definition_across_documents_is_flagged(tmp_path):
    env = {'JINSHU_DATA_DIR': str(tmp_path), 'JINSHU_SEMANTIC': '0'}
    with TestClient(create_app(env=env)) as c:
        c.get('/api/workspace/bootstrap')
        upload(c, notes(), name='理财笔记.txt')
        other = {t: f'{t}是本测试资料中的合成定义，用于检验条目切分是否逐字保留原文。第二句说明{t}的适用范围。' for t in TERMS}
        other['久期'] = '久期衡量债券价格对利率变化的敏感程度，以现金流加权平均期限表示。'
        doc = upload(c, notes(other, '第二章 另一本资料'), name='另一份笔记.txt')
        conflicts = [r for r in doc['review'] if r['kind'] == 'conflict']
        assert [r['title'] for r in conflicts] == ['久期'] and '理财笔记.txt' in conflicts[0]['detail']


def test_model_fallback_boundaries_are_verified():
    batch = ingest.numbered_lines([{'page': 3, 'text': '某资料\n市场风险\n价格变动带来的损失。\n操作风险\n流程或人员失误带来的损失。'}])
    good = [{'title': '市场风险', 'start': [3, 1], 'end': [3, 2]}, {'title': '操作风险', 'start': [3, 3], 'end': [3, 4]}]
    entries, problems = ingest.verify_segments(batch, good)
    assert [e['answer'] for e in entries] == ['价格变动带来的损失。', '流程或人员失误带来的损失。'] and not problems
    bad = [{'title': '编造的标题', 'start': [3, 1], 'end': [3, 2]}, {'title': '操作风险', 'start': [3, 3], 'end': [3, 9]},
           {'title': '市场风险', 'start': [3, 1], 'end': [3, 4]}, {'title': '操作风险', 'start': [3, 3], 'end': [3, 4]}]
    entries, problems = ingest.verify_segments(batch, bad)
    assert len(problems) == 3 and [e['title'] for e in entries] == ['市场风险'] or len(entries) <= 1


def test_model_segmentation_endpoint(tmp_path):
    env = {'JINSHU_DATA_DIR': str(tmp_path), 'JINSHU_SEMANTIC': '0', 'DEEPSEEK_API_KEY': 'test-only-not-a-real-provider-key'}
    proposal = json.dumps([{'title': '市场风险', 'start': [1, 1], 'end': [1, 2]}, {'title': '虚构', 'start': [1, 3], 'end': [1, 4]}], ensure_ascii=False)
    with TestClient(create_app(env=env, transport=httpx.MockTransport(lambda r: model_answer(proposal)))) as c:
        c.get('/api/workspace/bootstrap')
        doc = upload(c, '风险提示\n市场风险\n价格变动带来的损失。\n操作风险\n流程或人员失误带来的损失。'.encode(), name='风险.txt')
        assert doc['ingestion']['method'] == 'rules_insufficient'
        r = c.post(f"/api/private-library/{doc['id']}/segment", json={}).json()
        assert r['done'] and r['accepted'] == 1 and r['rejected'] and r['entries'] == 1
        listed = c.get('/api/private-library').json()['documents'][0]
        assert listed['ingestion']['method'] == 'model' and listed['entries'] == 1


def test_lookup_prefers_exact_heading():
    entries = qa_notes.parse([{'page': 1, 'text': '第一章 测试\n一、名词解释\n1.利率\n利率是借贷资金的价格。\n2.利率走廊\n利率走廊是上下限。'}])
    assert [e['title'] for e in qa_notes.lookup('什么是利率走廊', entries)] == ['利率走廊']
    assert [e['title'] for e in qa_notes.lookup('利率是什么', entries)] == ['利率']
    assert qa_notes.lookup('今天吃什么', entries) == []
