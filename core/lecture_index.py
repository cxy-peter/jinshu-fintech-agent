"""Course-video index: which lecture covers a topic, built from file names only.

A recorded course is often hundreds of hours of video with no text. Before any
transcription, the file names already carry a reliable table of contents:
course / chapter / lecture number / the topics of that lecture. This module
turns such a listing into a small JSON index that can be uploaded to "我的云端资料"
and answers "where is X taught" with the exact lecture and length. It reads
names and durations, never video content, and stores no course material.
"""
from __future__ import annotations

import re
from pathlib import PurePath

MARKER = 'jinshu_lecture_index'
_CHAPTER = re.compile(r'^第\s*(\d{1,3})\s*章\s*(.*)$')
_LECTURE = re.compile(r'^(?:第\s*(\d{1,4})\s*讲\s*|([A-Z]?\d{1,4})\s*[.、．_]\s*)(.*)$')
_TRAILING = re.compile(r'[（(]\s*(?:\d{1,2}|[上中下])\s*[）)]')
_SPLIT = re.compile(r'[、，,；;]')
_VIDEO = ('.mp4', '.mkv', '.flv', '.mov', '.avi', '.webm', '.m4v', '.mp3', '.m4a')


def _clean(text: str) -> str:
    text = _TRAILING.sub('', text)
    return re.sub(r'\s+', ' ', text).strip(' ·-_')


def topics_of(title: str) -> list[str]:
    out = []
    for part in _SPLIT.split(_clean(title)):
        part = _clean(part)
        part = re.sub(r'^(?:(?:注册会计师|财务成本管理|CPA)\s*)+', '', part)
        if len(part) >= 2 and part not in out:
            out.append(part)
    return out


def parse_entry(relative: str, seconds: float | None, course: str | None = None) -> dict | None:
    path = PurePath(relative.replace('\\', '/'))
    if path.suffix.lower() not in _VIDEO:
        return None
    parts = list(path.parts)
    course = course or (parts[0] if len(parts) > 1 else '课程')
    chapter_no, chapter = None, ''
    for folder in parts[1:-1]:
        m = _CHAPTER.match(folder)
        if m:
            chapter_no, chapter = int(m.group(1)), _clean(m.group(2))
        elif not chapter:
            chapter = _clean(folder)
    stem = path.stem
    m = _LECTURE.match(stem)
    number, title = (m.group(1) or m.group(2), m.group(3)) if m else (None, stem)
    tail = re.search(r'第\s*(\d{1,4})\s*讲\s*$', title)
    if not number and tail:
        number, title = tail.group(1), title[:tail.start()]
    title = _clean(title) or stem
    return {'course': course, 'chapter_no': chapter_no, 'chapter': chapter, 'number': number, 'title': title,
            'topics': topics_of(title) or [title], 'minutes': round(seconds / 60) if seconds else None,
            'file': str(path)}


def build(rows: list[tuple[str, float | None]], course_names: dict[str, str] | None = None) -> dict:
    lectures = []
    for relative, seconds in rows:
        top = PurePath(relative.replace('\\', '/')).parts[0]
        item = parse_entry(relative, seconds, (course_names or {}).get(top))
        if item:
            lectures.append(item)
    hours = sum(x['minutes'] or 0 for x in lectures) / 60
    return {MARKER: 1, 'lectures': lectures, 'courses': sorted({x['course'] for x in lectures}),
            'hours': round(hours, 1), 'note': '只含文件名与时长，不含课程内容。'}


def label(x: dict) -> str:
    where = f"第{x['chapter_no']:02d}章 {x['chapter']}" if x.get('chapter_no') else (x.get('chapter') or '')
    number = (f"第{x['number']}讲" if str(x['number']).isdigit() else str(x['number'])) if x.get('number') else ''
    length = f"（约 {x['minutes']} 分钟）" if x.get('minutes') else ''
    return ' · '.join(p for p in (x['course'], where, f'{number} {x["title"]}'.strip()) if p) + length


_ASK = re.compile(r'什么是|是什么|是啥|什么意思|怎么算|怎么做|怎么核算|怎么处理|如何|怎么|哪一讲|哪一章|在哪|讲了|请问|一下|吗|呢|？|\?|。')


def _common(a: str, b: str) -> int:
    """Length of the longest common substring."""
    best, prev = 0, [0] * (len(b) + 1)
    for ca in a:
        cur = [0]
        for j, cb in enumerate(b, 1):
            cur.append(prev[j - 1] + 1 if ca == cb else 0)
        best = max(best, max(cur))
        prev = cur
    return best


def lookup(query: str, lectures: list[dict], limit: int = 3) -> list[dict]:
    """Lectures sharing the longest run of characters with the question's subject (at least 3)."""
    core = _ASK.sub('', re.sub(r'\s+', '', query))
    if len(core) < 2:
        return []
    scored = []
    for x in lectures:
        best = max(((_common(core, t := re.sub(r'\s+', '', topic)), len(set(core) & set(t))) for topic in x['topics']), default=(0, 0))
        if best[0] >= min(3, len(core)):
            scored.append((best, x))
    if not scored:
        return []
    top = max(s for s, _ in scored)
    keep = [x for s, x in scored if s == top]
    return [{**x, 'label': label(x)} for x in keep[:limit]]


def is_index(obj) -> bool:
    return isinstance(obj, dict) and obj.get(MARKER) == 1 and isinstance(obj.get('lectures'), list)


def validate(obj: dict) -> list[dict]:
    out = []
    for x in obj['lectures'][:5000]:
        if not isinstance(x, dict) or not isinstance(x.get('title'), str) or not isinstance(x.get('topics'), list):
            raise ValueError('课程索引格式不正确：每讲需要 title 与 topics。')
        out.append({'course': str(x.get('course', ''))[:40], 'chapter_no': x.get('chapter_no') if isinstance(x.get('chapter_no'), int) else None,
                    'chapter': str(x.get('chapter', ''))[:60], 'number': str(x['number'])[:12] if x.get('number') else None,
                    'title': x['title'][:120], 'topics': [str(t)[:40] for t in x['topics'][:12]],
                    'minutes': x.get('minutes') if isinstance(x.get('minutes'), int) else None, 'file': str(x.get('file', ''))[:240]})
    return out
