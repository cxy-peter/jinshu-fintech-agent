"""Read-only MCP endpoint: the eight registered business tools over JSON-RPC.

Other agents (Claude Desktop, Cursor, an internal orchestrator) can list and
call the same deterministic tools the chat suggests. Scope is deliberately
narrow: the tools run only on the project's synthetic example data or the
built-in calendar, never call a model, never write state and never send
anything. Real business files stay with the user's own deployment.
"""
from __future__ import annotations

from . import VERSION, business_actions, business_catalog

PROTOCOL = '2025-06-18'
_TYPES = {'term_days': 'integer', 'frequency_days': 'integer', 'count': 'integer', 'threshold': 'integer',
          'decision_stage': 'integer', 'year': 'integer'}


def tool_list() -> list[dict]:
    out = []
    for t in business_catalog.catalog():
        props = {k: {'type': _TYPES.get(k, 'string'), 'description': v} for k, v in t['inputs'].items()}
        props['data_mode'] = {'type': 'string', 'enum': ['synthetic'] + (['cn_calendar'] if t['tool'] in business_actions.CALENDAR_TOOLS else []),
                              'description': 'synthetic=项目合成示例数据；cn_calendar=内置 2026 中国节假日日历'}
        out.append({'name': t['tool'], 'title': t['name'],
                    'description': t['scenario'] + ' 边界：' + '；'.join(t['boundaries']),
                    'inputSchema': {'type': 'object', 'properties': props, 'required': t['required_params'],
                                    'additionalProperties': False},
                    'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True,
                                    'openWorldHint': False}})
    return out


def _error(rid, code, message):
    return {'jsonrpc': '2.0', 'id': rid, 'error': {'code': code, 'message': message}}


def handle(message: dict) -> dict | None:
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
        return _error(None, -32600, 'Invalid Request')
    rid, method, params = message.get('id'), message['method'], message.get('params') or {}
    if rid is None:  # notification (e.g. notifications/initialized): no response
        return None
    if method == 'initialize':
        return {'jsonrpc': '2.0', 'id': rid, 'result': {
            'protocolVersion': PROTOCOL, 'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {'name': 'jinshu-business-tools', 'version': VERSION},
            'instructions': '只读工具：只在合成示例数据或内置日历上计算，不调用模型、不发送、不写入。结果需人工复核。'}}
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': rid, 'result': {}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': rid, 'result': {'tools': tool_list()}}
    if method == 'tools/call':
        name, args = params.get('name'), dict(params.get('arguments') or {})
        if name not in {t['tool'] for t in business_catalog.catalog()}:
            return _error(rid, -32602, f'Unknown tool: {name}')
        mode = args.pop('data_mode', 'synthetic')
        if mode not in ('synthetic', 'cn_calendar'):
            return _error(rid, -32602, 'data_mode 只能是 synthetic 或 cn_calendar；业务数据请在本机部署中使用')
        try:
            out = business_actions.run(name, args, mode, [])
        except business_actions.Blocked as exc:
            text = str(exc) + (('缺少：' + '、'.join(exc.missing)) if exc.missing else '')
            return {'jsonrpc': '2.0', 'id': rid, 'result': {'content': [{'type': 'text', 'text': text}], 'isError': True}}
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            return {'jsonrpc': '2.0', 'id': rid, 'result': {'content': [{'type': 'text', 'text': str(exc)[:220] or '参数不正确'}], 'isError': True}}
        body = {k: out[k] for k in ('tool', 'values', 'data_source', 'summary', 'tool_result', 'model_called', 'needs_human_review')}
        return {'jsonrpc': '2.0', 'id': rid, 'result': {
            'content': [{'type': 'text', 'text': '\n'.join(out['summary']) + f"\n数据来源：{out['data_source']}；需人工复核。"}],
            'structuredContent': body, 'isError': False}}
    return _error(rid, -32601, f'Method not found: {method}')
