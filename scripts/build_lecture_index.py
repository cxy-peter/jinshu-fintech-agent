"""Build a course-video index from file names (and durations when ffprobe is installed).

    python scripts/build_lecture_index.py "H:\\基础班" "H:\\基础班 财管" --name "基础班=CPA会计" --name "基础班 财管=CPA财管" --out 课程视频索引.json

Only names and lengths are read; video content is never opened beyond ffprobe's header read.
Upload the JSON to “我的云端资料”: questions then show which lecture covers the subject.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import lecture_index  # noqa: E402


def duration(path: Path, probe: str | None) -> float | None:
    if not probe:
        return None
    try:
        out = subprocess.run([probe, '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
                             capture_output=True, text=True, timeout=30, check=False).stdout.strip()
        return float(out) if out else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument('folders', nargs='+')
    ap.add_argument('--name', action='append', default=[], help='文件夹名=课程名')
    ap.add_argument('--out', default='课程视频索引.json')
    ap.add_argument('--no-duration', action='store_true')
    a = ap.parse_args(argv)
    names = dict(x.split('=', 1) for x in a.name)
    probe = None if a.no_duration else shutil.which('ffprobe')
    rows = []
    for folder in map(Path, a.folders):
        for f in sorted(folder.rglob('*')):
            if f.is_file() and f.suffix.lower() in lecture_index._VIDEO:
                rows.append((str(Path(folder.name) / f.relative_to(folder)), duration(f, probe)))
    index = lecture_index.build(rows, names)
    Path(a.out).write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"{len(index['lectures'])} 讲，约 {index['hours']} 小时 → {a.out}" + ('' if probe else '（未找到 ffprobe，未统计时长）'))
    return index


if __name__ == '__main__':
    main()
