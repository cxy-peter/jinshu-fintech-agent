"""Transcribe course videos on your own computer, only the lectures you pick.

    pip install faster-whisper nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
    python scripts/transcribe_lectures.py 课程视频索引.json --root "H:\\" --course CPA会计 --out H:\\金枢资料索引\\转写稿

On Windows the CUDA libraries installed by the two nvidia-* packages are found automatically.

- Runs locally (GPU if available, otherwise CPU). Video and audio never leave the machine.
- --only filters lectures by topic, so you can start with what the handouts lack.
- Each lecture's topics are given to the model as a prompt, which helps with terms such as 权益法 / 永续年金.
- Resumable: lectures that already have a transcript are skipped.
- Output: one .txt per lecture with [mm:ss] timestamps; upload them to “我的云端资料” for personal study.
  Machine transcripts contain errors: numbers and formulas must be checked against the handouts.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import lecture_index  # noqa: E402


def stamp(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f'{h}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def safe_name(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', '_', text)[:120]


def pick(lectures: list[dict], only: list[str]) -> list[dict]:
    if not only:
        return lectures
    return [x for x in lectures if any(term in x['title'] or any(term in t for t in x['topics']) for term in only)]


_DLL_HANDLES: list = []


def _cuda_dlls() -> None:
    """Windows: make the cuBLAS / cuDNN DLLs from the nvidia-* pip packages visible to CTranslate2."""
    if os.name != 'nt':
        return
    import site
    for base in site.getsitepackages() + [site.getusersitepackages()]:
        for bin_dir in Path(base).glob('nvidia/*/bin'):
            _DLL_HANDLES.append(os.add_dll_directory(str(bin_dir)))  # keep the handle alive
            os.environ['PATH'] = str(bin_dir) + os.pathsep + os.environ.get('PATH', '')


def load_model(name: str, device: str):
    _cuda_dlls()
    from faster_whisper import WhisperModel
    if device == 'auto':
        try:
            import ctranslate2
            device = 'cuda' if ctranslate2.get_cuda_device_count() > 0 else 'cpu'
        except Exception:
            device = 'cpu'
    compute = 'float16' if device == 'cuda' else 'int8'
    return WhisperModel(name, device=device, compute_type=compute), device


def transcribe(model, video: Path, lecture: dict, batch: int = 0) -> tuple[list[str], float]:
    # Simplified-Chinese prompt with punctuation: steers output to 简体 with sentence marks, and spells the topic terms.
    prompt = '以下是注册会计师课程的讲解，使用简体中文和标点。本讲涉及：' + '、'.join(lecture['topics']) + '。'
    if batch:
        from faster_whisper import BatchedInferencePipeline
        segments, info = BatchedInferencePipeline(model).transcribe(str(video), language='zh', initial_prompt=prompt,
                                                                     beam_size=5, batch_size=batch)
    else:
        segments, info = model.transcribe(str(video), language='zh', vad_filter=True, initial_prompt=prompt, beam_size=5)
    lines = [f'[{stamp(s.start)}] {s.text.strip()}' for s in segments if s.text.strip()]
    return lines, getattr(info, 'duration', 0.0)


def main(argv=None, model=None) -> list[dict]:
    ap = argparse.ArgumentParser()
    ap.add_argument('index')
    ap.add_argument('--root', required=True, help='索引里 file 路径的上级目录')
    ap.add_argument('--out', required=True)
    ap.add_argument('--only', action='append', default=[], help='只转写标题或知识点包含该词的讲次，可多次使用')
    ap.add_argument('--model', default='large-v3-turbo')
    ap.add_argument('--device', default='auto', choices=['auto', 'cuda', 'cpu'])
    ap.add_argument('--course', action='append', default=[], help='只处理这些课程（索引中的课程名）')
    ap.add_argument('--batch', type=int, default=-1, help='批量解码大小；默认 GPU 为 8、CPU 为 0（不批量）')
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args(argv)
    index = json.loads(Path(a.index).read_text(encoding='utf-8'))
    if not lecture_index.is_index(index):
        raise SystemExit('不是 build_lecture_index.py 生成的索引文件')
    chosen = pick(lecture_index.validate(index), a.only)
    if a.course:
        chosen = [x for x in chosen if x['course'] in a.course]
    if a.limit:
        chosen = chosen[:a.limit]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    device = 'given'
    if model is None and chosen:
        model, device = load_model(a.model, a.device)
    batch = a.batch if a.batch >= 0 else (8 if device == 'cuda' else 0)
    todo_minutes = sum(x['minutes'] or 0 for x in chosen)
    print(f'待处理 {len(chosen)} 讲（约 {todo_minutes / 60:.1f} 小时）；设备 {device}；模型 {a.model}；批量 {batch or "否"}')
    log = out / '转写记录.csv'
    new_log = not log.exists()
    done = []
    for x in chosen:
        target = out / (safe_name(lecture_index.label(x)) + '.txt')
        if target.exists():
            done.append({'lecture': x['title'], 'skipped': True})
            continue
        video = Path(a.root) / x['file']
        if not video.exists():
            print('找不到视频，跳过：', video)
            continue
        start = time.time()
        lines, duration = transcribe(model, video, x, batch)
        header = [f'# {lecture_index.label(x)}', f'来源视频：{x["file"]}',
                  '机器转写稿，仅供个人学习；数字、公式与专有名词请以讲义为准。', '']
        tmp = target.with_suffix('.part')
        tmp.write_text('\n'.join(header + lines) + '\n', encoding='utf-8')
        tmp.replace(target)
        spent = time.time() - start
        speed = f'，{duration / spent:.1f} 倍速' if duration and spent else ''
        print(f'完成 {lecture_index.label(x)}：{len(lines)} 段，用时 {spent / 60:.1f} 分钟{speed}')
        done.append({'lecture': x['title'], 'segments': len(lines), 'file': str(target)})
        with log.open('a', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            if new_log:
                w.writerow(['讲次', '视频分钟', '用时分钟', '倍速', '段数', '设备', '模型'])
                new_log = False
            w.writerow([lecture_index.label(x), round(duration / 60, 1), round(spent / 60, 1),
                        round(duration / spent, 1) if spent else '', len(lines), device, a.model])
    return done


if __name__ == '__main__':
    main()
