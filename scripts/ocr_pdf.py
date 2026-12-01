"""OCR image-only PDF pages into a page-separated text file for “我的云端资料”.

    pip install pymupdf rapidocr-onnxruntime
    python scripts/ocr_pdf.py 讲义文件夹或PDF ... --out 输出文件夹

- Pages that already have a text layer keep it; only image pages are OCR'd (models ship inside the wheel, runs offline).
- Output: one .txt per PDF, pages separated by form feed (\\f), so page numbers survive import.
- Copy-restricted PDFs (no copy permission) are skipped, not unlocked.
- OCR makes mistakes in numbers and formulas: check against the original before relying on them.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

MIN_NATIVE = 40


def native_chars(text: str) -> int:
    return len(re.sub(r'\s', '', text))


def ocr_page(engine, page, dpi: int) -> str:
    import numpy as np
    pix = page.get_pixmap(dpi=dpi)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3]
    result, _ = engine(img)
    if not result:
        return ''
    # Sort boxes top-to-bottom, then left-to-right; boxes on one visual line are joined with a space.
    boxes = sorted(((min(p[1] for p in r[0]), min(p[0] for p in r[0]), r[1]) for r in result), key=lambda b: (b[0], b[1]))
    lines, current, top = [], [], None
    for y, x, text in boxes:
        if top is not None and y - top > 12:
            lines.append(' '.join(t for _, t in sorted(current)))
            current = []
        if not current:
            top = y
        current.append((x, text))
    if current:
        lines.append(' '.join(t for _, t in sorted(current)))
    return '\n'.join(lines)


def convert(pdf: Path, out_dir: Path, engine, dpi: int = 150) -> dict:
    import fitz
    doc = fitz.open(pdf)
    if doc.needs_pass:
        return {'file': pdf.name, 'skipped': '需要密码'}
    if doc.is_encrypted or (doc.permissions & fitz.PDF_PERM_COPY) == 0:
        return {'file': pdf.name, 'skipped': '设置了禁止复制，不做 OCR 绕过'}
    pages, ocr_count = [], 0
    for page in doc:
        text = page.get_text()
        if native_chars(text) < MIN_NATIVE:
            text = ocr_page(engine, page, dpi)
            ocr_count += 1
        pages.append(text.strip())
    target = out_dir / (pdf.stem + '.txt')
    target.write_text('\f'.join(pages) + '\n', encoding='utf-8')
    return {'file': pdf.name, 'pages': len(pages), 'ocr_pages': ocr_count, 'chars': sum(map(len, pages)), 'out': str(target)}


def main(argv=None) -> list[dict]:
    ap = argparse.ArgumentParser()
    ap.add_argument('inputs', nargs='+')
    ap.add_argument('--out', required=True)
    ap.add_argument('--dpi', type=int, default=150)
    a = ap.parse_args(argv)
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for item in map(Path, a.inputs):
        files += sorted(item.glob('*.pdf')) if item.is_dir() else [item]
    rows = []
    for f in files:
        row = convert(f, out, engine, a.dpi)
        rows.append(row)
        print(row, flush=True)
    return rows


if __name__ == '__main__':
    sys.exit(0 if main() else 1)
