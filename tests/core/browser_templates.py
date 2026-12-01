"""Real Chromium: templates page shows inputs, rules and a reproducible example; tool results render as tables."""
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
BASE = 'http://127.0.0.1:8885'
checks, errors = [], []
data = tempfile.TemporaryDirectory(prefix='jinshu-templates-')
env = {k: v for k, v in os.environ.items() if not k.startswith(('DEEPSEEK_', 'JINSHU_ACCESS_'))}
env['JINSHU_DATA_DIR'] = data.name
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'index:app', '--host', '127.0.0.1', '--port', '8885'],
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
        page = browser.new_page(viewport={'width': 1440, 'height': 1000}, accept_downloads=True)
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(BASE)
        page.locator('[data-tab="templates"]').click()
        detail = page.locator('#template-detail')
        expect(detail.locator('h2')).to_have_text('周报数据质检')
        expect(page.locator('#template-picker button')).to_have_count(8)
        expect(detail).to_contain_text('保留前导零')
        expect(detail).to_contain_text('周报表格整理规范')
        expect(detail.locator('.flow-steps li')).to_have_count(5)
        checks.append('weekly_template_rule_and_steps_visible')

        with page.expect_download() as info:
            detail.get_by_role('button', name='下载 CSV 模板').click()
        content = Path(info.value.path()).read_text(encoding='utf-8-sig')
        assert content.splitlines()[0] == '登记编码,名称,规模万元,区间收益率,数据日期'
        checks.append('csv_template_downloads_with_required_header')

        detail.get_by_role('button', name='运行示例并展示结果').click()
        compare = detail.locator('.weekly-compare')
        expect(compare).to_contain_text('原始 → 清洗后 对照')
        expect(compare.locator('td.cell-missing')).to_have_count(1)
        assert compare.locator('td.cell-changed').count() >= 8
        expect(detail.locator('.result-view')).to_contain_text('需要处理 · 1 项')
        checks.append('weekly_example_before_after_highlighted')

        bad = Path(data.name) / 'weekly_raw.csv'
        bad.write_text('登记编码,名称,规模万元,区间收益率,数据日期\n000001,甲,1,1%,2026-08-30\n000001,甲,1,1%,2026-08-30\n000002,乙,12,34,abc,2026-08-30\n', encoding='utf-8')
        detail.locator('.upload-check input[type=file]').first.set_input_files(str(bad))
        report = detail.locator('.import-report').first
        expect(report).to_contain_text('拒绝 2 行')
        expect(report).to_contain_text('列数多于表头')
        expect(report).to_contain_text('主键重复')
        checks.append('uploaded_csv_gets_row_level_import_report')

        page.locator('#template-picker button', has_text='同口径产品对标').click()
        detail.get_by_role('button', name='运行 SQL 复算').click()
        expect(detail).to_contain_text('✓ 与 Python 结果一致')
        expect(detail.locator('details', has_text='查看 SQL')).to_have_count(1)
        checks.append('sql_recompute_matches_python')

        page.locator('#template-picker button', has_text='财务三表勾稽').click()
        expect(detail.locator('h2')).to_have_text('财务三表勾稽')
        detail.get_by_role('button', name='运行示例并展示结果').click()
        expect(detail.locator('.result-view')).to_contain_text('勾稽差额')
        checks.append('other_tool_example_reproduces')

        detail.get_by_role('button', name='在业务工具页打开同一示例').click()
        expect(page.locator('#tool-select')).to_have_value('statements')
        page.wait_for_function("document.getElementById('tool-examples').checked")
        page.locator('#run-tool').click()
        expect(page.locator('#tool-table .data-table').first).to_be_visible()
        checks.append('tools_tab_renders_result_table')

        page.locator('[data-tab="chat"]').click()
        page.locator('#query').fill('清洗周报里的千分位、百分数，保留登记编码前导零')
        page.locator('#search-only').click()
        card = page.locator('.business-suggestions .card').first
        card.get_by_role('button', name='查看模板与示例').click()
        expect(detail.locator('h2')).to_have_text('周报数据质检')
        checks.append('chat_suggestion_links_to_template')

        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator('[data-tab="templates"]').click()
        overflow = page.evaluate('document.documentElement.scrollWidth - window.innerWidth')
        assert overflow <= 1, overflow
        checks.append('mobile_no_page_overflow')
        browser.close()
finally:
    server.terminate()
print(json.dumps({'passed': len(checks), 'checks': checks, 'page_errors': errors}, ensure_ascii=False))
if errors or len(checks) != 9:
    sys.exit(1)
