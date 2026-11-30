"""Real Chromium: a chat suggestion is filled in, confirmed and run without a model call."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
BASE = 'http://127.0.0.1:8881'
checks, errors = [], []
temporary = tempfile.TemporaryDirectory(prefix='jinshu-chat-actions-')
env = {k: v for k, v in os.environ.items() if not k.startswith(('DEEPSEEK_', 'JINSHU_ACCESS_'))}
env['JINSHU_DATA_DIR'] = temporary.name
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'index:app', '--host', '127.0.0.1', '--port', '8881'],
                          cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
try:
    for _ in range(80):
        try:
            with urllib.request.urlopen(BASE + '/api/status', timeout=1):
                break
        except Exception:
            time.sleep(.1)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=os.getenv('CHROMIUM_PATH') or shutil.which('chromium') or shutil.which('google-chrome'),
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(BASE)
        page.locator('#query').fill('从2026-09-25起，每两周发行，共3期，生成排期')
        page.locator('#search-only').click()
        card = page.locator('.business-suggestions .card').first
        expect(card).to_contain_text('发行与发送排期')
        expect(card.locator('[data-param="start"]')).to_have_value('2026-09-25')
        expect(card.locator('[data-param="count"]')).to_have_value('3')
        expect(card.locator('[data-param="frequency_days"]')).to_have_value('14')
        checks.append('suggestion_prefilled_from_question')

        card.locator('button[data-run]').click()
        expect(card.locator('.action-result')).to_contain_text('还缺少参数')
        assert 'missing' in (card.locator('[data-param="term_days"]').get_attribute('class') or '')
        checks.append('missing_value_blocked_and_highlighted')

        card.locator('[data-param="term_days"]').fill('30')
        card.locator('button[data-run]').click()
        result = card.locator('.action-result')
        expect(result).to_contain_text('内置 2026 中国节假日日历')
        expect(result).to_contain_text('第1期：募集结束 2026-09-24，成立 2026-09-28（顺延）')
        expect(result).to_contain_text('未调用模型')
        checks.append('confirmed_run_shows_code_summary')

        history = page.evaluate('history.map(m=>m.content).join("\\n")')
        assert '业务工具结果' in history and '2026-09-28' in history
        checks.append('result_added_to_chat_history_for_follow_up')

        result.get_by_role('button', name='到业务工具页复核与导出').click()
        expect(page.locator('#tool-select')).to_have_value('issuance')
        assert json.loads(page.locator('#tool-values').input_value())['term_days'] == 30
        assert 'calendar.json' in json.loads(page.locator('#tool-sources').input_value())
        page.locator('#run-tool').click()
        expect(page.locator('#tool-result')).to_contain_text('2026-09-28')
        checks.append('handoff_to_tools_tab_reproduces_result')
        browser.close()
finally:
    server.terminate()
print(json.dumps({'passed': len(checks), 'checks': checks, 'page_errors': errors}, ensure_ascii=False))
if errors or len(checks) != 5:
    sys.exit(1)
