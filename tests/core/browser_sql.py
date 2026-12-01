"""Real Chromium: SQL asset library — find, try on synthetic data, submit, review and publish."""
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
BASE = 'http://127.0.0.1:8888'
checks, errors = [], []
data = tempfile.TemporaryDirectory(prefix='jinshu-sql-')
env = {k: v for k, v in os.environ.items() if not k.startswith(('DEEPSEEK_', 'JINSHU_ACCESS_'))}
env.update(JINSHU_DATA_DIR=data.name, JINSHU_DEMO_ACCOUNTS='1', JINSHU_SEMANTIC='0')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'index:app', '--host', '127.0.0.1', '--port', '8888'],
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

        def login(user):
            if page.locator('#ws-logout').is_visible():
                page.locator('#ws-logout').click()
                expect(page.locator('#ws-login')).to_be_visible()
            if not page.locator('#ws-user').is_visible():
                page.locator('#workspace-account').click()
            page.locator('#ws-user').fill(user); page.locator('#ws-pass').fill('demo-' + user); page.locator('#ws-login').click()
            expect(page.locator('#ws-logout')).to_be_visible()

        page.locator('[data-tab="sql"]').click()
        builtin = page.locator('[data-asset="builtin-benchmark"]')
        expect(builtin).to_contain_text('同口径产品区间收益与最大回撤 · v1 · 已发布')
        builtin.get_by_role('button', name='在合成数据上试跑').click()
        expect(builtin.locator('.data-table tbody tr')).to_have_count(6)
        checks.append('builtin_asset_runs_on_synthetic_data')

        page.locator('#sql-search').fill('不存在的关键词')
        page.locator('#sql-search-go').click()
        expect(page.locator('#sql-list')).to_contain_text('没有找到匹配的查询')
        page.locator('#sql-search').fill('')
        checks.append('search_filters')

        login('operations')
        page.locator('[data-tab="sql"]').click()
        page.locator('#sql-name').fill('周报区间收益率缺失清单')
        page.locator('#sql-desc').fill('列出周报中区间收益率缺失的产品，供补数前核对。')
        page.locator('#sql-tags').fill('周报,质检')
        page.locator('#sql-params').fill('day|数据日期|2026-08-30')
        page.locator('#sql-text').fill('SELECT reg_code, name, data_date FROM weekly_report WHERE period_return IS NULL AND data_date = :day')
        page.locator('#sql-form button').click()
        expect(page.locator('#sql-form-note')).to_contain_text('检查全部通过')
        draft = page.locator('.sql-asset', has_text='周报区间收益率缺失清单')
        expect(draft).to_contain_text('草稿')
        expect(draft.locator('.gate-list')).to_contain_text('✓ 能在合成库上运行')
        checks.append('submitted_query_checked')

        login('reviewer')
        page.locator('[data-tab="sql"]').click()
        draft = page.locator('.sql-asset', has_text='周报区间收益率缺失清单')
        draft.get_by_role('button', name='审核发布').click()
        expect(page.locator('.sql-asset', has_text='周报区间收益率缺失清单')).to_contain_text('已发布')
        expect(page.locator('.sql-asset', has_text='周报区间收益率缺失清单').get_by_role('link', name='导出 .sql 到本机执行')).to_be_visible()
        checks.append('reviewer_publishes_and_export_available')

        page.locator('[data-tab="operations"]').click()
        expect(page.locator('#ops-alerts')).to_contain_text('审计台账：哈希链完整')
        checks.append('audit_ledger_verified_on_operations_page')

        page.locator('[data-tab="chat"]').click()
        page.locator('#query').fill('对标产品编码SIM0O01，从2026-06-01到2026-08-30的净值表现')
        page.locator('#search-only').click()
        card = page.locator('.business-suggestions .card', has_text='同口径产品对标').first
        expect(card.locator('.suggest-hint')).to_contain_text('是否指')
        card.locator('.suggest-hint button', has_text='SIM0001').click()
        expect(card.locator('[data-param="product"]')).to_have_value('SIM0001')
        checks.append('product_code_typo_offers_did_you_mean')

        page.set_viewport_size({'width': 390, 'height': 844})
        assert page.evaluate('document.documentElement.scrollWidth - window.innerWidth') <= 1
        checks.append('mobile_no_page_overflow')
        browser.close()
finally:
    server.terminate()
print(json.dumps({'passed': len(checks), 'checks': checks, 'page_errors': errors}, ensure_ascii=False))
if errors or len(checks) != 7:
    sys.exit(1)
