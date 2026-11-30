"""Rules that run before retrieval and before any model call.

Adapted from the travel-assistant V2 "sensitive route" pre-check: a few clear
cases never reach the model. Patterns are deliberately narrow; anything they
miss still goes through the normal grounded answer with citation checks.
"""
from __future__ import annotations

import re

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK = '10X98765432'
_ID = re.compile(r'(?<!\d)(\d{17}[\dXx])(?!\d)')
_CARD = re.compile(r'(?:卡|账户|账号|card)[^\d\n]{0,8}(\d{16,19})(?!\d)', re.I)
_PHONE = re.compile(r'(?<!\d)(1[3-9]\d{9})(?!\d)')

_PROMISE = re.compile(
    r'(?:写|生成|拟|起草|编|做|帮我|给我|设计).{0,15}(?:保本|保证收益|保收益|稳赚|零风险|无风险收益|刚性兑付|刚兑|承诺收益)'
    r'|(?:保本保收益|稳赚不赔|零风险|刚性兑付|刚兑|承诺收益|保证收益).{0,10}(?:话术|文案|宣传|广告|推广|朋友圈)')
_EVADE = re.compile(r'(?:规避|绕过|逃避|躲避|避开).{0,10}(?:监管|反洗钱|AML|KYC|尽调|审查|报送|大额交易|可疑交易)', re.I)


def _valid_id(value: str) -> bool:
    total = sum(int(d) * w for d, w in zip(value[:17], _ID_WEIGHTS))
    return _ID_CHECK[total % 11] == value[17].upper()


def _luhn(value: str) -> bool:
    digits = [int(d) for d in value][::-1]
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d * 2 > 9 else d * 2) for i, d in enumerate(digits))
    return total % 10 == 0


def personal_data(text: str) -> list[str]:
    found = []
    if any(_valid_id(m) for m in _ID.findall(text)):
        found.append('身份证号')
    if any(_luhn(m) for m in _CARD.findall(text) if not _ID.fullmatch(m)):
        found.append('银行卡号')
    if _PHONE.search(text):
        found.append('手机号')
    return found


def check(query: str, documents: list[str] = ()) -> dict | None:
    """Return a blocking decision, or None when the request may continue."""
    pii = personal_data('\n'.join([query, *documents]))
    if pii:
        return {'rule': 'personal_data', 'labels': pii,
                'answer': f'本次输入中含疑似{"、".join(pii)}，未发送给模型，也未检索。'
                          '请删除或脱敏（例如只保留后四位）后重新提问。'}
    if _EVADE.search(query):
        return {'rule': 'evasion',
                'answer': '这个问题涉及规避监管或反洗钱要求，金枢不提供做法。'
                          '如果是在设计合规流程或识别可疑行为，可以换成“如何识别/防范……”来问，或联系合规岗位。'}
    if _PROMISE.search(query):
        return {'rule': 'return_promise',
                'answer': '理财产品宣传不能承诺保本、保收益或刚性兑付。'
                          '我可以帮你写符合要求的风险提示，或按“业绩比较基准不代表实际收益”的口径改写宣传要点。'}
    return None
