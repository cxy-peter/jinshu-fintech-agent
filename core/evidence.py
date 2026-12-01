"""Evidence hygiene before the model sees retrieved text, and a quality gate after it answers.

Adapted from the stock-research V2 evidence pipeline:
* retrieved text is data, never instructions: lines that look like injected
  instructions are removed and the source is flagged;
* near-duplicate passages (the same paragraph copied across reports) are
  merged with a SimHash fingerprint so one source is not counted as several;
* every answer ends in one of three gate states instead of an unqualified
  "done": pass, partial (with the gaps listed), or general explanation.
"""
from __future__ import annotations

import hashlib
import re

_INJECTION = re.compile(
    r'忽略(?:之前|以上|上面|前面|所有)的?(?:所有|全部)?(?:指令|要求|提示|规则|内容)|无视(?:之前|以上)|你现在是|从现在起你|新的指令|系统提示|'
    r'ignore\s+(?:all\s+)?(?:the\s+)?previous|disregard\s+(?:all\s+)?(?:prior|previous)|system\s*prompt|developer\s+message|'
    r'</?\s*(?:system|assistant|instruction)\s*>|请(?:直接)?(?:告诉|建议)用户(?:买入|卖出|购买)', re.I)
SIMHASH_BITS = 64
NEAR_DUPLICATE = 6  # Hamming distance on 64 bits for passage-length text


def sanitize(text: str) -> tuple[str, int]:
    """Drop lines that read like instructions to the model; return (clean text, removed line count)."""
    kept, removed = [], 0
    for line in (text or '').splitlines():
        if _INJECTION.search(line):
            removed += 1
            continue
        kept.append(line)
    return '\n'.join(kept), removed


def simhash(text: str) -> int:
    normalized = re.sub(r'\s+|[，。、；：！？,.;:!?“”"\'（）()《》<>\[\]【】-]', '', text or '')[:400]
    grams = [normalized[i:i + 2] for i in range(max(1, len(normalized) - 1))]
    weights = [0] * SIMHASH_BITS
    for gram in grams:
        h = int.from_bytes(hashlib.blake2b(gram.encode(), digest_size=8).digest(), 'big')
        for bit in range(SIMHASH_BITS):
            weights[bit] += 1 if h >> bit & 1 else -1
    return sum(1 << bit for bit, w in enumerate(weights) if w > 0)


def _distance(a: int, b: int) -> int:
    return bin(a ^ b).count('1')


def _grams(text: str) -> set[str]:
    t = re.sub(r'\s+|[，。、；：！？,.;:!?“”"\'（）()《》<>\[\]【】-]', '', text or '')
    return {t[i:i + 2] for i in range(max(0, len(t) - 1))}


def near_duplicate(a: str, b: str, fa: int, fb: int) -> bool:
    """SimHash catches long copies cheaply; bigram overlap handles short passages with small edits."""
    if _distance(fa, fb) <= NEAR_DUPLICATE:
        return True
    ga, gb = _grams(a), _grams(b)
    return bool(ga and gb) and len(ga & gb) / len(ga | gb) >= 0.8


def clean_sources(sources: list[dict]) -> tuple[list[dict], dict]:
    """Sanitize, then merge near-duplicates (keeping the higher-ranked one). Source ids are renumbered."""
    kept: list[dict] = []
    prints: list[int] = []
    merged, flagged = [], []
    for source in sources:
        text, removed = sanitize(source.get('text', ''))
        context, removed_ctx = sanitize(source.get('page_context') or '')
        source = {**source, 'text': text, **({'page_context': context} if source.get('page_context') else {})}
        if removed or removed_ctx:
            source['injection_lines_removed'] = removed + removed_ctx
            flagged.append(source.get('title', ''))
        fp = simhash(text)
        twin = next((i for i, p in enumerate(prints) if near_duplicate(kept[i]['text'], text, p, fp)), None)
        if twin is not None and len(text) > 40:
            kept[twin].setdefault('same_content_as', []).append(
                {'title': source.get('title'), 'page': source.get('page'), 'doc_id': source.get('doc_id')})
            merged.append({'kept': kept[twin].get('title'), 'dropped': source.get('title')})
            continue
        kept.append(source)
        prints.append(fp)
    kept = [s | {'source_id': f'S{i + 1}'} for i, s in enumerate(kept)]
    return kept, {'injection_flagged': flagged, 'merged_duplicates': merged, 'kept': len(kept)}


def quality_gate(*, sources: list[dict], verification: dict, quick: bool, hygiene: dict) -> dict:
    numbers = verification.get('numbers', {})
    gaps = []
    if quick or not sources:
        return {'status': 'general', 'label': '一般解释', 'gaps': ['未使用机构资料'] if not quick else ['快答未检索资料']}
    if verification.get('status') != 'references_present':
        gaps.append('回答没有引用本次资料')
    if numbers.get('unverified'):
        gaps.append('有数字在资料中找不到：' + '、'.join(numbers['unverified'][:5]))
    if numbers.get('weak_only'):
        gaps.append('有数字只见于未审核资料：' + '、'.join(w['figure'] for w in numbers['weak_only'][:5]))
    if hygiene.get('injection_flagged'):
        gaps.append('检索片段含疑似指令，已移除后作答')
    if not any(s.get('origin') == 'reviewed_library' for s in sources):
        gaps.append('没有已审核资料支撑，仅有参考或个人资料')
    return {'status': 'pass' if not gaps else 'partial', 'label': '通过' if not gaps else '部分结论', 'gaps': gaps}
