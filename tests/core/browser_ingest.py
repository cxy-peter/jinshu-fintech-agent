"""Real Chromium: upload study notes to the private library, see the import report, get a verbatim direct answer."""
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
from test_ingest import notes  # noqa: E402

BASE = 'http://127.0.0.1:8887'
checks, errors = [], []
data = tempfile.TemporaryDirectory(prefix='jinshu-ingest-')
env = {k: v for k, v in os.environ.items() if not k.startswith(('DEEPSEEK_', 'JINSHU_ACCESS_'))}
env.update(JINSHU_DATA_DIR=data.name, JINSHU_SEMANTIC='0')
server = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'index:app', '--host', '127.0.0.1', '--port', '8887'],
                          cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
try:
    for _ in range(80):
        try:
            with urllib.request.urlopen(BASE + '/api/status', timeout=1):
                break
        except Exception:
            time.sleep(.1)
    path = Path(data.name) / '理财笔记.txt'
    path.write_bytes(notes())
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=os.getenv('CHROMIUM_PATH') or shutil.which('chromium') or shutil.which('google-chrome'),
                                    args=['--no-sandbox', '--disable-dev-shm-usage'])
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(BASE)
        page.locator('[data-tab="library"]').click()
        page.locator('#cloud-files').set_input_files(str(path))
        panel = page.locator('#cloud-list .ingestion').first
        expect(panel).to_contain_text('导入报告 · 规则切分 · 23 个条目', timeout=20000)
        expect(panel).to_contain_text('自测 23/23')
        expect(panel).to_contain_text('没有需要复核的例外')
        checks.append('import_report_visible')
        result = page.evaluate("""async()=>{const r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({query:'什么是巨额赎回？',consent:true,use_private_library:true})});return r.json();}""")
        assert result['entry_answer'] and '巨额赎回是本测试资料中的合成定义' in result['answer'], result
        checks.append('direct_answer_from_entry')

        from core import lecture_index
        idx_path = Path(data.name) / '课程视频索引.json'
        idx_path.write_text(json.dumps(lecture_index.build([('基础班 财管/第09章 理财产品/第61讲 申购、巨额赎回.mp4', 3720.0)],
                                                           {'基础班 财管': 'CPA财管'}), ensure_ascii=False), encoding='utf-8')
        page.locator('#cloud-files').set_input_files(str(idx_path))
        expect(page.locator('#cloud-list')).to_contain_text('课程视频索引 · 1 讲', timeout=20000)
        page.locator('[data-tab="chat"]').click()
        page.locator('#use-private-cloud').check()
        page.locator('#query').fill('什么是巨额赎回？')
        page.locator('#consent').check()
        page.locator('#send').click()
        expect(page.locator('.related-lectures').last).to_contain_text('第09章 理财产品 · 第61讲 申购、巨额赎回', timeout=20000)
        checks.append('related_lecture_shown_under_answer')
        browser.close()
finally:
    server.terminate()
print(json.dumps({'passed': len(checks), 'checks': checks, 'page_errors': errors}, ensure_ascii=False))
if errors or len(checks) != 3:
    sys.exit(1)
