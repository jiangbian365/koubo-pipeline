"""流水线编排：一次分析、一次导出。"""
from __future__ import annotations

import json
import shutil
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path

import numpy as np

from . import DEFAULT_FONT
from . import audio, edit, filler, subtitle
from .asr import SenseVoice

WORK_ROOT = Path(__file__).resolve().parent.parent / "work"


@dataclass
class Params:
    silence_db: float | None = None   # None = 自动
    min_pause_ms: int = 280
    keep_pause_ms: int = 250      # 每处气口最多保留多少毫秒，0 = 全删
    max_chars: int = 18
    language: str = "zh"
    font: str = DEFAULT_FONT
    font_size: int = 62
    margin_v: int = 210
    width: int = 1080
    height: int = 1920
    fps: int = 30
    encoder: str = "auto"
    video_mode: str = "original"   # original=原画面直剪  cover=封面图背景  none=只要音频字幕
    quality: str = "fast"          # fast=硬编快  best=软编高质量


@dataclass
class Job:
    id: str
    src: Path
    info: dict
    params: Params
    segments: list[audio.Segment] = field(default_factory=list)
    threshold: float = 0.0
    progress: dict = field(default_factory=lambda: {"phase": "idle", "pct": 0, "msg": ""})
    outputs: list = field(default_factory=list)
    created: float = field(default_factory=time.time)

    @property
    def dir(self) -> Path:
        return WORK_ROOT / self.id

    def to_dict(self) -> dict:
        speech = [s for s in self.segments if s.kind == "speech"]
        kept = [s for s in speech if not s.deleted]
        ranges = audio.plan_ranges(self.segments, keep_pause_ms=self.params.keep_pause_ms)
        planned = sum(b - a for a, b in ranges)
        orig = self.info.get("duration", 0) or 0
        return {
            "id": self.id,
            "filename": self.src.name,
            "info": self.info,
            "threshold": self.threshold,
            "params": asdict(self.params),
            "progress": self.progress,
            "outputs": self.outputs,
            "stats": {
                "speech_count": len(speech),
                "kept_count": len(kept),
                "orig_duration": round(orig, 2),
                "kept_duration": round(planned, 2),
                "removed_pause": round(max(0.0, orig - planned), 2),
                "chunks": len(edit.chunks_by_marker(self.segments)),
            },
            "segments": [s.to_dict() for s in self.segments],
        }


def create_job(src: Path, name: str | None = None) -> Job:
    """把上传/选择的文件挪进任务目录并读取元信息。"""
    job_id = uuid.uuid4().hex[:12]
    src_dir = WORK_ROOT / job_id / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    dest = src_dir / (name or Path(src).name)
    if Path(src).resolve() != dest.resolve():
        shutil.move(str(src), str(dest))
    info = audio.probe_media(dest)
    return Job(id=job_id, src=dest, info=info, params=Params())


def analyze(job: Job, params: Params | None = None) -> Job:
    """跑气口检测 + 识别。"""
    if params:
        job.params = params
    p = job.params

    def report(phase: str, pct: int, msg: str = ""):
        job.progress = {"phase": phase, "pct": int(pct), "msg": msg}

    report("decode", 5, "解码音频")
    samples = audio.decode(job.src, sr=16000, mono=True)

    report("detect", 15, "检测气口")
    segs, thr = audio.detect(samples, 16000, silence_db=p.silence_db,
                            min_pause_ms=p.min_pause_ms)
    job.segments, job.threshold = segs, thr

    speech = [s for s in segs if s.kind == "speech"]
    if not speech:
        job.progress = {"phase": "done", "pct": 100, "msg": "没检测到人声，试试调低静音阈值"}
        return job

    report("asr", 20, f"识别中（{len(speech)} 个语段）")
    model = SenseVoice.get(num_threads=4, language=p.language)

    def on_progress(done: int, total: int):
        report("asr", 20 + 75 * done / max(1, total), f"识别 {done}/{total}")

    model.transcribe(samples, 16000, segs, on_progress=on_progress)
    repeated = filler.mark_repeats(segs)
    if repeated:
        report("done", 100, f"分析完成，发现 {repeated} 处疑似重复")
    else:
        report("done", 100, "分析完成")
    return job


PREVIEW_SR = 16000


def preview_audio(job: Job, dest: Path) -> Path:
    """按当前语段裁一份试听音频。

    降到 16k 单声道只为让浏览器快点加载完，音质不代表成片。
    """
    ranges = audio.plan_ranges(job.segments, keep_pause_ms=job.params.keep_pause_ms)
    if not ranges:
        raise ValueError("所有语段都被删除了，至少要保留一段")
    samples, sr = audio.decode_native(job.src, PREVIEW_SR)
    cut, _ = audio.apply_ranges(samples, sr, ranges)
    audio.write_wav(dest, cut, sr)
    return dest


def export(job: Job, cover: Path | None = None, want_mp4: bool = False,
           formats: tuple[str, ...] = ("wav", "mp3")) -> list[dict]:
    """按当前段落状态导出；有切片点时按切片点拆成多条。"""
    p = job.params
    out_dir = job.dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(job.src.name).stem

    sr = int(job.info.get("sample_rate") or 44100)
    samples, sr = audio.decode_native(job.src, sr)

    groups = edit.chunks_by_marker(job.segments)
    if not groups:
        raise ValueError("所有语段都被删除了，至少要保留一段")

    files: list[dict] = []
    for gi, group in enumerate(groups, 1):
        name = stem if len(groups) == 1 else f"{stem}_第{gi}条"
        files += _render_group(job, group, samples, sr, out_dir, name, p,
                               cover if len(groups) == 1 or want_mp4 else None,
                               want_mp4, formats)

    job.outputs = [{"name": f["name"], "kind": f["kind"],
                    "size": f["path"].stat().st_size} for f in files]
    return [{"name": f["name"], "kind": f["kind"], "size": f["path"].stat().st_size}
            for f in files]


def _render_group(job: Job, group: list[audio.Segment], samples, sr: int, out_dir: Path,
                  stem: str, p: Params, cover: Path | None, want_mp4: bool,
                  formats: tuple[str, ...]) -> list[dict]:
    """把一组语段渲染成一套文件。"""
    ranges = audio.plan_ranges(group, keep_pause_ms=p.keep_pause_ms)
    if not ranges:
        return []

    cut, mapping = audio.apply_ranges(samples, sr, ranges)
    wav_path = out_dir / f"{stem}_成片.wav"
    audio.write_wav(wav_path, cut, sr)

    cues = subtitle.build_cues(group, mapping, max_chars=p.max_chars)
    subs = subtitle.write_subs(cues, out_dir, f"{stem}_字幕", {
        "width": p.width, "height": p.height, "font": p.font,
        "font_size": p.font_size, "margin_v": p.margin_v,
    })

    files = [{"name": wav_path.name, "path": wav_path, "kind": "audio"}]
    if "mp3" in formats:
        mp3 = out_dir / f"{stem}_成片.mp3"
        audio.to_mp3(wav_path, mp3)
        files.append({"name": mp3.name, "path": mp3, "kind": "audio"})
    files += [{"name": subs["srt"].name, "path": subs["srt"], "kind": "sub"},
              {"name": subs["ass"].name, "path": subs["ass"], "kind": "sub"}]

    if want_mp4:
        mp4 = out_dir / f"{stem}_成片.mp4"
        mode = p.video_mode
        if mode == "original" and job.info.get("has_video"):
            from .render import cut_video
            orig = [(m["orig_start"], m["orig_end"]) for m in mapping]
            cut_video(job.src, orig, mp4, subs_ass=subs["ass"],
                      quality=p.quality, fps=float(job.info.get("fps") or 0))
        else:
            from .render import compose_mp4
            compose_mp4(wav_path, subs["ass"], mp4, cover=cover, width=p.width,
                        height=p.height, fps=p.fps, encoder=p.encoder)
        files.append({"name": mp4.name, "path": mp4, "kind": "video"})

    decision = {
        "source": job.src.name,
        "chunk": stem,
        "orig_duration": job.info.get("duration"),
        "output_duration": round(len(cut) / sr, 3),
        "silence_threshold_db": job.threshold,
        "min_pause_ms": p.min_pause_ms,
        "keep_pause_ms": p.keep_pause_ms,
        "removed_segments": [
            {"start": s.start, "end": s.end, "text": s.text}
            for s in group if s.deleted
        ],
        "kept_ranges": [{"orig_start": m["orig_start"], "orig_end": m["orig_end"],
                         "new_start": m["new_start"]} for m in mapping],
        "cues": [{"start": c.start, "end": c.end, "text": c.text} for c in cues],
    }
    dec_path = out_dir / f"{stem}_剪辑决策.json"
    dec_path.write_text(json.dumps(decision, ensure_ascii=False, indent=2), encoding="utf-8")
    files.append({"name": dec_path.name, "path": dec_path, "kind": "meta"})
    return files
