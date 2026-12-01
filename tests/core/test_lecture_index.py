"""Course-video index from file names: parse, look up, upload to the private library, point answers to lectures."""
import json

from fastapi.testclient import TestClient

from core import ingest, lecture_index as li
from core.app import create_app
from test_ingest import notes
from test_private_library import upload

ROWS = [
    ('基础班/19. 成本法、权益法.mp4', 4020.0),
    ('基础班/20. 权益法.mp4', 3240.0),
    ('基础班/A158. 公允价值计量.mp4', 4713.6),
    ('基础班 财管/第03章 价值评估基础/第28讲 预付年金、递延年金、永续年金(1).mp4', 3720.0),
    ('基础班 财管/第19章 业绩评价/第142讲 经济增加值的计算方法、会计调整、优点缺点.mp4', 3142.0),
    ('基础班 财管/变动/注册会计师 财务成本管理 实物期权第1讲.mp4', 4031.3),
    ('基础班 财管/讲义/第03章.pdf', None),
]


def index():
    return li.build(ROWS, {'基础班': 'CPA会计', '基础班 财管': 'CPA财管'})


def test_parse_chapters_numbers_and_topics():
    idx = index()
    assert len(idx['lectures']) == 6 and idx['hours'] == 6.3  # the PDF is not a lecture
    by = {x['title']: x for x in idx['lectures']}
    annuity = by['预付年金、递延年金、永续年金']
    assert annuity['chapter_no'] == 3 and annuity['number'] == '28' and annuity['topics'] == ['预付年金', '递延年金', '永续年金']
    assert by['公允价值计量']['number'] == 'A158'
    option = next(x for x in idx['lectures'] if x['chapter'] == '变动')
    assert option['number'] == '1' and option['topics'] == ['实物期权']
    assert li.label(annuity) == 'CPA财管 · 第03章 价值评估基础 · 第28讲 预付年金、递延年金、永续年金（约 62 分钟）'


def test_lookup_picks_the_lecture_that_names_the_subject():
    lec = index()['lectures']
    assert [x['number'] for x in li.lookup('什么是永续年金？', lec)] == ['28']
    assert [x['number'] for x in li.lookup('权益法怎么核算', lec)] == ['19', '20']
    assert [x['number'] for x in li.lookup('经济增加值怎么算', lec)] == ['142']
    assert li.lookup('什么是LPR', lec) == [] and li.lookup('吗', lec) == []


def test_upload_index_then_answers_point_to_lectures(tmp_path):
    env = {'JINSHU_DATA_DIR': str(tmp_path), 'JINSHU_SEMANTIC': '0'}
    with TestClient(create_app(env=env)) as c:
        c.get('/api/workspace/bootstrap')
        upload(c, notes({'永续年金': '永续年金是无限期定额支付的年金，没有终值。第二句是合成说明。', **{f'术语{i}': f'术语{i}的合成定义，用于凑够条目数量。' for i in range(25)}}),
               name='财管笔记.txt')
        doc = upload(c, json.dumps(index(), ensure_ascii=False).encode(), name='课程视频索引.json')
        assert doc['ingestion']['method'] == 'lecture_index' and doc['lectures'] == 6 and 'lectures_blob' not in doc
        d = c.post('/api/chat', json={'query': '什么是永续年金？', 'consent': True, 'use_private_library': True}).json()
        assert d['entry_answer'] and '无限期定额支付' in d['answer']
        assert d['related_lectures'][0]['label'].startswith('CPA财管 · 第03章 价值评估基础 · 第28讲')
        plain = c.post('/api/chat', json={'query': '什么是永续年金？', 'consent': True}).json()
        assert 'related_lectures' not in plain


def test_ordinary_json_is_not_treated_as_an_index(tmp_path):
    env = {'JINSHU_DATA_DIR': str(tmp_path), 'JINSHU_SEMANTIC': '0'}
    with TestClient(create_app(env=env)) as c:
        c.get('/api/workspace/bootstrap')
        doc = upload(c, json.dumps({'lectures': [{'title': 'x'}]}).encode(), name='other.json')
        assert doc['ingestion']['method'] != 'lecture_index' and not doc.get('lectures')


def test_slide_handouts_with_only_headers_are_flagged_for_ocr():
    header = '6_存货            ︱       预习班'
    pages = [{'page': i, 'text': f'{header.replace("  ", " " * (i % 3 + 1))}\n\n\n{i}'} for i in range(1, 5)]
    pages.append({'page': 5, 'text': header + '\n例题 甲公司2×23年9月1日结存B材料30000件，每件实际成本为10元。'})
    assert ingest.image_pages(pages) == [1, 2, 3, 4]
    assert ingest.report(pages, [], 'rules_insufficient')['flags'][0]['kind'] == 'ocr_needed'


def test_build_script_reads_names_only(tmp_path):
    import importlib.util
    from pathlib import Path
    root = tmp_path / '基础班 财管' / '第03章 价值评估基础'
    root.mkdir(parents=True)
    (root / '第28讲 预付年金、递延年金、永续年金.mp4').write_bytes(b'not a real video')
    spec = importlib.util.spec_from_file_location('b', Path(__file__).resolve().parents[2] / 'scripts' / 'build_lecture_index.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    out = tmp_path / 'idx.json'
    idx = mod.main([str(tmp_path / '基础班 财管'), '--name', '基础班 财管=CPA财管', '--out', str(out), '--no-duration'])
    assert li.is_index(json.loads(out.read_text(encoding='utf-8'))) and idx['lectures'][0]['course'] == 'CPA财管'


def test_transcribe_script_filters_resumes_and_writes_timestamps(tmp_path):
    import importlib.util
    from pathlib import Path
    from types import SimpleNamespace
    root = tmp_path / 'H'
    for rel, _ in ROWS:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'x')
    idx = tmp_path / 'idx.json'
    idx.write_text(json.dumps(index(), ensure_ascii=False), encoding='utf-8')
    prompts = []

    class Fake:
        def transcribe(self, path, **kw):
            prompts.append(kw['initial_prompt'])
            segs = [SimpleNamespace(start=0.0, text='今天讲权益法'), SimpleNamespace(start=65.2, text='初始投资成本的调整')]
            return iter(segs), SimpleNamespace(duration=120.0)
    spec = importlib.util.spec_from_file_location('t', Path(__file__).resolve().parents[2] / 'scripts' / 'transcribe_lectures.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    args = [str(idx), '--root', str(root), '--out', str(tmp_path / 'out'), '--only', '权益法']
    first = mod.main(args, model=Fake())
    assert len(first) == 2 and all(not x.get('skipped') for x in first)
    text = (tmp_path / 'out' / (mod.safe_name(li.label(index()['lectures'][0])) + '.txt')).read_text(encoding='utf-8')
    assert '[01:05] 初始投资成本的调整' in text and '机器转写稿' in text and '权益法' in prompts[0]
    assert all(x.get('skipped') for x in mod.main(args, model=Fake()))


def test_form_feed_text_keeps_page_numbers(tmp_path):
    from core.private_library import parse_document
    pages, _, location = parse_document('第一页正文内容\f第二页：存货的初始计量\f'.encode(), name='讲义.txt')
    assert location == 'physical_pdf_page' and [p['page'] for p in pages] == [1, 2] and '存货' in pages[1]['text']
    plain, _, loc2 = parse_document('没有分页符'.encode(), name='x.txt')
    assert loc2 == 'logical_text_section' and len(plain) == 1


def test_ocr_script_keeps_text_layers_ocrs_image_pages_and_skips_copy_protected(tmp_path):
    import importlib.util
    from pathlib import Path

    import pytest
    fitz = pytest.importorskip('fitz')
    pdf = tmp_path / 'handout.pdf'
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), 'Inventory is measured at cost. ' * 3)
    doc.new_page()  # blank page stands in for a scanned slide
    doc.save(pdf)
    locked = tmp_path / 'locked.pdf'
    doc.save(locked, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw='owner', user_pw='', permissions=fitz.PDF_PERM_PRINT)
    spec = importlib.util.spec_from_file_location('o', Path(__file__).resolve().parents[2] / 'scripts' / 'ocr_pdf.py')
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    calls = []

    def engine(img):
        calls.append(img.shape)
        return [([[0, 10], [50, 10], [50, 20], [0, 20]], '存货按成本计量', 0.99)], None
    row = mod.convert(pdf, tmp_path, engine)
    assert row['pages'] == 2 and row['ocr_pages'] == 1 and len(calls) == 1
    text = (tmp_path / 'handout.txt').read_text(encoding='utf-8').split('\f')
    assert 'Inventory is measured at cost' in text[0] and text[1].strip() == '存货按成本计量'
    assert 'skipped' in mod.convert(locked, tmp_path, engine)
