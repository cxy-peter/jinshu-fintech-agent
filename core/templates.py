"""Input templates and worked examples for each business tool, built from the synthetic files.

Everything here is read-only and synthetic. It lets a reader see, on the page,
which file a tool needs, which columns matter and how they are written, the
written rule the tool follows, and what the tool does to an example.
"""
from __future__ import annotations

import csv
import io
import json
from functools import lru_cache

from jinshu.fixtures import DATA
from jinshu.tools import FILES

_FILES = {**FILES, 'material_fill': FILES['issuance']}
_RULE_DOC = {'weekly_report': 'weekly_v1.md', 'wealth_benchmark': 'benchmark_v1.md', 'issuance': 'calendar_v2.md',
             'material_fill': 'calendar_v2.md', 'statements': 'financial_v1.md', 'onboarding': 'onboarding_v1.md',
             'kep': 'kep_v1.md', 'strategy': 'feature_v1.md'}

# Columns the tool code actually reads, with how a person should fill them.
_COLUMNS = {
    'weekly_raw.csv': {
        '登记编码': '文本；保留前导零，如 000123（Excel 中先设为文本格式）',
        '名称': '产品名称',
        '规模万元': '数字，单位万元；可带千分位，如 1,032.50；括号表示负数',
        '区间收益率': '百分数，如 1.10%；缺失写 -- 或留空，不能写 0',
        '数据日期': 'YYYY-MM-DD；同一登记编码同一日期只能一行',
    },
    'products.csv': {
        '产品编码': '唯一编码', '产品全称': '全称',
        '投资性质': '同口径筛选字段', '运作模式': '同口径筛选字段', '风险等级': '同口径筛选字段',
        '持有期限': '同口径筛选字段', '代销渠道': '同口径筛选字段', '币种': '同口径筛选字段',
    },
    'nav.csv': {
        '产品编码': '与 products.csv 对应', '净值日期': 'YYYY-MM-DD；须覆盖共同起止日',
        '累计净值': '正数；同一产品同一日期只能一行',
    },
    'onboarding.csv': {
        'field': '字段名', 'source': '采集来源', 'available_stage': '最早可用节点 1–4', 'owner': '负责团队',
    },
    'cases.csv': {'case_id': '案件内部编号', 'case_no': '案件号（/ 与 - 视为相同）', 'reference_no': '参考号，可空'},
    'mails.csv': {'message_id': '邮件记录编号', 'case_no': '案件号', 'reference_no': '参考号',
                  'delivery': '送达状态：delivered / unknown 等'},
    'features.csv': {'name': '特征名', 'event': '对应事件', 'status_filter': '状态过滤', 'dedup_key': '去重键',
                     'window': '统计窗口', 'refresh': '刷新频率'},
    'statements.csv': {
        'year': '年度', 'assets': '资产', 'liabilities': '负债', 'equity': '所有者权益',
        'cfo': '经营现金流', 'cfi': '投资现金流', 'cff': '筹资现金流', 'fx': '汇率影响',
        'net_cash_change': '现金净变动', 'opening_cash': '期初现金', 'ending_cash': '期末现金',
        'unit': '单位', 'scope': '合并/单体',
    },
}
_CALENDAR_FIELDS = {
    'version': '日历版本号（必填）', 'holidays': '非工作日数组 YYYY-MM-DD（必填）',
    'workdays': '调休上班的周末（可选）', 'coverage_start': '日历覆盖起始日（建议填）',
    'coverage_end': '日历覆盖截止日（建议填，排期超出即停止）',
}
_STEPS = {
    'weekly_report': ['读入原始周报', '检查必需列与主键重复', '清洗千分位/百分数，保留前导零', '缺失值保留并列出', '输出清洗表与问题清单'],
    'wealth_benchmark': ['按六项属性筛同口径产品', '核对共同起止日净值', '计算区间收益率与最大回撤', '计算样本中位数与分位', '人工复核口径后使用'],
    'issuance': ['载入带版本的日历', '按周期推算拟成立日', '遇非工作日顺延', '推算募集结束与到期日', '标出顺延与日历覆盖问题'],
    'material_fill': ['复用同一排期计算', '带入产品名称与日期', '列出需人工确认的要素', '预览材料草稿'],
    'statements': ['读取年度三表字段', '缺字段则阻断，不补零', '校验三个勾稽等式', '输出差额'],
    'onboarding': ['选定决策节点', '对照每个字段的最早可用节点', '区分当前可用与未来信息'],
    'kep': ['按案件号匹配邮件', '无果再按参考号', '区分唯一/歧义/未找到', '未找到需人工复核'],
    'strategy': ['核对特征已登记', '核对事件对应', '生成关闭状态的阈值候选', '等待审批'],
}


def load_csv(name: str) -> list[dict]:
    return _csv(name)


def _csv(name: str) -> list[dict]:
    with (DATA / name).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def _template_csv(columns: list[str], rows: list[dict]) -> str:
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for row in rows[:2]:
        writer.writerow([row.get(c, '') for c in columns])
    return '﻿' + buffer.getvalue()


def _file(name: str) -> dict:
    if name.endswith('.json'):
        data = json.loads((DATA / name).read_text(encoding='utf-8-sig'))
        return {'name': name, 'kind': 'json', 'fields': _CALENDAR_FIELDS,
                'sample': {k: (v[:8] if isinstance(v, list) else v) for k, v in data.items()},
                'row_count': len(data.get('holidays', [])), 'template': json.dumps(
                    {'version': 'MY-CALENDAR-v1', 'coverage_start': '2026-01-01', 'coverage_end': '2026-12-31',
                     'holidays': ['2026-10-01', '2026-10-02'], 'workdays': ['2026-10-10']}, ensure_ascii=False, indent=2)}
    rows = _csv(name)
    required = _COLUMNS.get(name, {})
    columns = list(required) or [c for c in rows[0] if c != 'synthetic']
    return {'name': name, 'kind': 'csv', 'fields': required, 'columns': columns,
            'all_columns': list(rows[0].keys()) if rows else columns,
            'sample': rows[:8], 'row_count': len(rows), 'template': _template_csv(columns, rows)}


def _rule(tool: str) -> dict:
    name = _RULE_DOC[tool]
    text = (DATA / name).read_text(encoding='utf-8-sig')
    return {'name': name, 'text': text[:4000]}


@lru_cache(maxsize=1)
def catalog() -> list[dict]:
    from .business_catalog import catalog as business
    out = []
    for item in business():
        tool = item['tool']
        out.append({'tool': tool, 'name': item['name'], 'scenario': item['scenario'], 'boundaries': item['boundaries'],
                    'inputs': item['inputs'], 'examples': item['examples'], 'steps': _STEPS.get(tool, []),
                    'files': [_file(n) for n in _FILES[tool]], 'rule': _rule(tool), 'synthetic': True})
    return out
