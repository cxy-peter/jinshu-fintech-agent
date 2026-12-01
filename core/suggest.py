"""Autocomplete and "did you mean" for product codes, document titles and SQL asset names.

Ranking: exact > prefix > contains > fuzzy (edit distance). The fuzzy step only
suggests; it never silently replaces what the user typed.
"""
from __future__ import annotations


def distance(a: str, b: str, cap: int = 3) -> int:
    """Levenshtein distance with an early exit once every cell exceeds cap."""
    a, b = a.lower(), b.lower()
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def tolerance(q: str) -> int:
    return 0 if len(q) < 3 else 1 if len(q) < 6 else 2


def rank(q: str, items: list[dict], limit: int = 8) -> list[dict]:
    """items: {value, label, kind}. Matches on value or label."""
    q = q.strip()
    if not q:
        return items[:limit]
    ql, tol, scored = q.lower(), tolerance(q), []
    for it in items:
        keys = [it['value'].lower(), it.get('label', '').lower()]
        if ql in (keys[0], keys[1]):
            score, how = 0, 'exact'
        elif any(k.startswith(ql) for k in keys):
            score, how = 1, 'prefix'
        elif any(ql in k for k in keys):
            score, how = 2, 'contains'
        else:
            # Compare against the whole value and against same-length windows of the label.
            d = distance(ql, keys[0], tol)
            label = keys[1]
            for start in range(0, max(1, len(label) - len(ql) + 1)):
                if d == 0:
                    break
                d = min(d, distance(ql, label[start:start + len(ql)], tol))
            if d > tol:
                continue
            score, how = 3 + d, 'fuzzy'
        scored.append((score, len(it['value']), it['value'], it | {'match': how}))
    return [x[3] for x in sorted(scored, key=lambda x: x[:3])[:limit]]


def did_you_mean(q: str, values: list[str], limit: int = 3) -> list[str]:
    q = q.strip()
    tol = max(1, tolerance(q))
    hits = sorted((distance(q, v, tol), v) for v in values)
    return [v for d, v in hits if d <= tol][:limit]
