"""Real Chromium: release gates and revision alerts render and can be acted on.

State is seeded through the same app with only the model HTTP transport mocked,
then the actual index:app serves that SQLite store to the browser.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from core.app import create_app  # noqa: E402
from test_governed import TEXT, model  # noqa: E402

BASE = 'http://127.0.0.1:8883'
checks, errors = [], []
data = tempfile.TemporaryDirectory(prefix='jinshu-governance-')
env = {'DEEPSEEK_API_KEY': 'test-only-key', 'JINSHU_DATA_DIR': data.name, 'JINSHU_DEMO_ACCOUNTS': '1', 'JINSHU_SEMANTIC': '0'}


def seed():
    with TestClient(create_app(env=env, transport=httpx.MockTransport(model))) as c:
        def login(user):
            assert c.post('/api/workspace/login', json={'username': user, 'password': 'demo-' + user}).status_code == 200
        def doc(version, text):
            login('editor')
            return c.post('/api/library', json={'title': '排期资料', 'topic': 'calendar', 'text': text,
                                                'department': 'dept_release', 'version': version}).json()['id']
        def publish(did):
            login('reviewer')
            assert c.post('/api/library/' + did + '/review', json={'decision': 'approve', 'reason': '核对', 'external_allowed': True}).status_code == 200
        c.get('/api/workspace/bootstrap'); did = doc(1, TEXT); publish(did)
        ids = []
        for q in ['排期开始日怎么填？', '节假日如何顺延？', '修改输入后怎么做？']:
            a = c.post('/api/chat', json={'query': q, 'consent': True, 'use_library': True, 'persist': True, 'department': 'dept_release'}).json()
            ids.append(c.post('/api/feedback', json={'conversation_id': a['conversation_id'], 'trace_id': a['trace_id'], 'resolved': False,
                              'category': 'retrieval', 'expected_docs': [did], 'share_context': True}).json()['id'])
        login('operations')
        sid = c.post('/api/skills', json={'feedback_ids': ids, 'terms': ['发行频率'], 'top_k': 6, 'reason': '排期问题召回不足'}).json()['id']
        c.post('/api/skills/' + sid, json={'action': 'replay'})
        publish(doc(2, TEXT + '\n第四条 新版本复核。'))


seed()
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'index:app', '--host', '127.0.0.1', '--port', '8883'],
                          cwd=ROOT, env={**{k: v for k, v in os.environ.items() if not k.startswith('DEEPSEEK_')}, **env},
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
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
        page.locator('#workspace-account').click()
        page.locator('#ws-user').fill('operations'); page.locator('#ws-pass').fill('demo-operations'); page.locator('#ws-login').click()
        expect(page.locator('#ws-logout')).to_be_visible()
        page.locator('[data-tab="operations"]').click()
        alerts = page.locator('#revision-alerts')
        expect(alerts).to_contain_text('资料改版提醒 · 待复核 5')
        expect(alerts).to_contain_text('v1 → v2')
        expect(alerts).to_contain_text('条已保存回答引用了旧版本')
        checks.append('revision_alerts_listed_with_versions')

        first = alerts.locator('[data-alert]').first
        first.get_by_role('button', name='标记已复核').click()
        expect(page.locator('#notice')).to_contain_text('请写明复核结论')
        first = alerts.locator('[data-alert]').first
        first.locator('input').fill('已改标到新版本')
        first.get_by_role('button', name='标记已复核').click()
        expect(alerts).to_contain_text('资料改版提醒 · 待复核 4')
        expect(alerts).to_contain_text('已复核：已改标到新版本')
        checks.append('alert_review_requires_note_and_updates')

        page.locator('[data-tab="replay"]').click()
        skill = page.locator('#skill-list .card').first
        expect(skill).to_contain_text('改动理由：排期问题召回不足')
        expect(skill.locator('.gate-list li')).to_have_count(8)
        expect(skill.locator('.gate-list')).to_contain_text('✓ 样本充足')
        expect(skill.locator('.gate-list')).to_contain_text('! 留出集不退化')
        checks.append('replay_gates_rendered')

        def ui_login(user):
            if page.locator('#ws-logout').is_visible():
                page.locator('#ws-logout').click()
                expect(page.locator('#ws-login')).to_be_visible()
            page.locator('#ws-user').fill(user); page.locator('#ws-pass').fill('demo-' + user); page.locator('#ws-login').click()
            expect(page.locator('#ws-logout')).to_be_visible()

        page.locator('[data-tab="operations"]').click()
        for box in page.locator('[data-feedback]').all():
            box.check()
        page.locator('#lesson-tags').fill('顺延')
        page.locator('#lesson-text').fill('先核对日历版本和覆盖范围，再判断是否顺延')
        page.locator('#lesson-check').fill('日历是否覆盖到期日')
        page.locator('#lesson-reason').fill('排期顺延类问题常漏查日历覆盖范围')
        page.locator('#lesson-form button').click()
        lesson = page.locator('#lesson-list .card').first
        expect(lesson).to_contain_text('草稿')
        expect(lesson.locator('.gate-list li')).to_have_count(6)
        expect(lesson.locator('.gate-list')).to_contain_text('✓ 不背答案')
        checks.append('lesson_card_drafted_with_gates')

        ui_login('reviewer')
        page.locator('[data-tab="operations"]').click()
        page.locator('#lesson-list .card').first.get_by_role('button', name='审核启用').click()
        expect(page.locator('#lesson-list .card').first).to_contain_text('在用')
        checks.append('lesson_card_activated_by_other_account')

        page.locator('[data-tab="library"]').click()
        active = page.locator('#library-list .card', has_text='· active ·').first
        active.get_by_role('button', name='下线').click()
        expect(page.locator('#notice')).to_contain_text('请写明下线理由')
        active.locator('input').last.fill('浏览器验收测试资料')
        active.get_by_role('button', name='下线').click()
        expect(page.locator('#library-list')).to_contain_text('已下线：浏览器验收测试资料')
        checks.append('reviewer_withdraws_material')
        page.screenshot(path=str(Path(tempfile.gettempdir()) / 'jinshu-governance.png'), full_page=True)
        browser.close()
finally:
    server.terminate()
print(json.dumps({'passed': len(checks), 'checks': checks, 'page_errors': errors}, ensure_ascii=False))
if errors or len(checks) != 6:
    sys.exit(1)
