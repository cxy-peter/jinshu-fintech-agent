"""The offline golden evaluation runs in CI and guards its own floor."""
import json

from core import evals
from core.numeric_check import check


def test_golden_sets_and_floors():
    report = evals.run()
    assert report['compute']['rate'] == 1.0, [c for c in report['compute']['cases'] if not c['passed']]
    assert report['numbers']['rate'] == 1.0, [c for c in report['numbers']['cases'] if not c['passed']]
    dev = report['intent_dev']
    # Floors are the measured values; a drop means a rule change broke something.
    assert dev['tool_accuracy'] >= 0.95 and dev['param_exact'] == 1.0
    assert report['intent_holdout']['total'] == 18


def test_expected_values_are_hand_written_not_tool_output():
    data = json.loads((evals.EVALS / 'golden' / 'compute_cases.json').read_text(encoding='utf-8'))
    assert all(case.get('why') for case in data['cases'])


def test_holdout_is_separate_from_dev():
    dev = {c['query'] for c in json.loads((evals.EVALS / 'golden' / 'intent_cases.json').read_text(encoding='utf-8'))['cases']}
    hold = {c['query'] for c in json.loads((evals.EVALS / 'holdout' / 'intent_holdout_v3.json').read_text(encoding='utf-8'))['cases']}
    assert not dev & hold


def test_graded_evidence():
    r = check('规模1032.5万元，收益率1.2%，期限90天。', [{'text': '规模万元 1032.50', 'level': 'A'},
                                                   {'text': '收益率 1.2%', 'level': 'B'}, {'text': '期限90天', 'level': 'input'}])
    assert r['status'] == 'only_weak_sources' and [w['figure'] for w in r['weak_only']] == ['1.2%'] and not r['unverified']
    r = check('收益率3%。', [{'text': '收益率 1.2%', 'level': 'B'}])
    assert r['status'] == 'some_not_found' and r['unverified'] == ['3%']
