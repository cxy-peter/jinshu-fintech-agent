"""Question-and-answer study notes: split pages into entries and answer term questions from them directly.

Study notes such as exam review books are lists of "N.term" headings followed by
the answer. Page-level retrieval mixes several entries on one page, so a term
question is first looked up as an entry: when the question names an entry
heading, the answer is that entry's own text with its page, and no model is
needed. The entries are derived per private document and never shared.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter

_DOTS = re.compile(r'\.{6,}|…{3,}')
_CHAPTER = re.compile(r'^\s*第[一二三四五六七八九十百零\d]+章\s*(\S.{0,30})$')
_SECTION = re.compile(r'^\s*[一二三四五六七八九十]+\s*[、.．]\s*(名词解释|简答论述|简答题?|论述题?|计算题?|名词)\s*$')
_ENTRY = re.compile(r'^\s*(\d{1,3})\s*[.．、]\s*(\S.{0,48}?)\s*$')
_QUESTION_WORDS = re.compile(
    r'什么是|是什么意思|是什么|什么叫|何为|何谓|请?解释(?:一下)?|名词解释|含义|的定义|定义|简述|论述|谈谈|说说|怎么理解|如何理解|'
    r'请问|一下|呢|吗|？|\?|。|！|!')


def normalize(text: str) -> str:
    return re.sub(r'[\s,，.。、；;：:！!？?“”"\'（）()《》<>【】\[\]—\-·]', '', text or '').lower()


def heading_key(title: str) -> str:
    """Comparable form of a heading: drop bracketed notes, question words and a trailing English gloss."""
    t = re.sub(r'\s+', '', title or '')
    t = re.sub(r'[（(][^）)]{0,40}[）)]', '', t)
    t = _QUESTION_WORDS.sub('', t)
    t = re.sub(r'[A-Za-z][A-Za-z\s/&]*$', '', t.strip()) or t
    return normalize(t)


def _boilerplate(pages: list[dict]) -> set[str]:
    counts = Counter(line.strip() for p in pages for line in set(p['text'].splitlines()) if line.strip())
    return {line for line, n in counts.items() if n >= max(3, len(pages) // 2) and not _ENTRY.match(line)}


def toc(pages: list[dict]) -> list[dict]:
    """Table-of-contents entries (title + printed page), used as independent ground truth."""
    out, chapter, section = [], '', ''
    for p in pages:
        for line in p['text'].splitlines():
            if not _DOTS.search(line):
                continue
            title = _DOTS.split(line)[0].strip()
            page = re.findall(r'(\d+)\s*$', line)
            if not page:
                continue
            if m := _CHAPTER.match(title):
                chapter = title
                continue
            if m := _SECTION.match(title):
                section = m.group(1)
                continue
            if m := _ENTRY.match(title):
                out.append({'chapter': chapter, 'section': section, 'number': int(m.group(1)),
                            'title': m.group(2).strip(), 'page': int(page[0])})
    return out


def parse(pages: list[dict]) -> list[dict]:
    """Split body pages into entries; table-of-contents pages are skipped."""
    noise = _boilerplate(pages)
    entries: list[dict] = []
    chapter = section = ''
    expected = 1
    current = None
    for p in pages:
        lines = [l for l in p['text'].splitlines() if l.strip() and l.strip() not in noise]
        if sum(bool(_DOTS.search(l)) for l in lines) >= 3:
            continue  # table of contents
        for line in lines:
            stripped = line.strip()
            if stripped.isdigit():
                continue  # printed page number
            if m := _CHAPTER.match(stripped):
                chapter, section, expected, current = stripped, '', 1, None
                continue
            if m := _SECTION.match(stripped):
                section, expected, current = m.group(1), 1, None
                continue
            m = _ENTRY.match(stripped)
            # A heading must continue the numbering of its section; numbered lines
            # inside an answer usually break the sequence and stay in the answer.
            title = m.group(2) if m else ''
            bare = re.sub(r'[（(][^）)]*[）)]', '', title)
            heading = (m and section and int(m.group(1)) == expected and '，' not in bare and ',' not in bare
                       and title.count('（') == title.count('）') and title.count('(') == title.count(')'))
            if heading:
                current = {'chapter': chapter, 'section': section, 'number': expected,
                           'title': m.group(2).strip(), 'page': p['page'], 'lines': []}
                entries.append(current)
                expected += 1
                continue
            if current is not None:
                current['lines'].append(stripped)
    for e in entries:
        e['answer'] = '\n'.join(e.pop('lines')).strip()
        e['key'] = heading_key(e['title'])
    return [e for e in entries if e['answer'] and e['key']]


def looks_like_notes(entries: list[dict]) -> bool:
    return len(entries) >= 20


def lookup(query: str, entries: list[dict]) -> list[dict]:
    """Entries whose heading the question names (several when the notes repeat a term). Empty when unsure."""
    core = heading_key(query)
    full = normalize(query)
    if len(core) < 2:
        return []
    scored = []
    for e in entries:
        key = e['key']
        if not key:
            continue
        if key == core:
            score = 3.0 + len(key)
        elif key in full and len(key) >= 2:
            score = 1.0 + len(key) / max(len(full), 1)
        elif core in key and len(core) / len(key) >= 0.6:
            score = 1.0 + len(core) / len(key)
        else:
            continue
        scored.append((score, e))
    if not scored:
        return []
    top = max(score for score, _ in scored)
    best_key = next(e['key'] for score, e in scored if score == top)
    return [e for score, e in scored if e['key'] == best_key][:3]


def answer_text(entries: list[dict], title: str) -> str:
    parts = []
    for entry in entries:
        where = '、'.join(x for x in (entry['chapter'], entry['section']) if x)
        parts.append(f"【{entry['title']}】（《{title}》第 {entry['page']} 页 · {where}）\n{entry['answer']}")
    return '\n\n'.join(parts)


def evaluate(pages: list[dict]) -> dict:
    """Ask every table-of-contents entry back as a question; the printed page is the answer key."""
    entries = parse(pages)
    truth = toc(pages)
    rows = []
    for t in truth:
        q = (f"什么是{t['title']}" if t['section'].startswith('名词') else t['title'])
        hits = lookup(q, entries)
        ok = any(h['key'] == heading_key(t['title']) and abs(h['page'] - t['page']) <= 1 for h in hits)
        rows.append({'question': q, 'expected_page': t['page'], 'got': [h['title'] for h in hits],
                     'got_page': [h['page'] for h in hits], 'ok': ok})
    return {'entries_parsed': len(entries), 'toc_entries': len(truth), 'correct': sum(r['ok'] for r in rows),
            'accuracy': sum(r['ok'] for r in rows) / len(rows) if rows else None,
            'misses': [r for r in rows if not r['ok']][:30]}


def _pages_from_pdf(path: str) -> list[dict]:
    import fitz  # PyMuPDF; only for this offline command
    doc = fitz.open(path)
    return [{'page': i + 1, 'text': doc[i].get_text()} for i in range(doc.page_count)]


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='离线评测问答笔记切分与直答（资料留在本机，不入库）')
    ap.add_argument('pdf')
    args = ap.parse_args()
    report = evaluate(_pages_from_pdf(args.pdf))
    print(json.dumps({k: v for k, v in report.items() if k != 'misses'}, ensure_ascii=False))
    for m in report['misses']:
        print('  未命中', m)
