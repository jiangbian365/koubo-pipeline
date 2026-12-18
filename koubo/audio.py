"""音频引擎：解码、气口检测、剪接。"""
from __future__ import annotations

import json
import shutil
import subprocess
import wave
from dataclasses import dataclass, asdict
from pathlib import Path

import numpy as np

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"


def _find_tool(tool: str) -> str:
    """优先用系统 PATH，找不到就用包里自带的 ffmpeg 目录。"""
    p = shutil.which(tool)
    if p:
        return p
    root = Path(__file__).resolve().parent.parent
    for name in (f"{tool}.exe", tool):
        cand = root / "ffmpeg" / name
        if cand.exists():
            return str(cand)
    return tool


FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")


def ffmpeg_exists() -> bool:
    return shutil.which("ffmpeg") is not None or Path(FFMPEG).exists()


def _require_ffmpeg() -> str:
    if not ffmpeg_exists():
        raise RuntimeError("未找到 ffmpeg，请先安装并加入 PATH，或放到程序目录的 ffmpeg/ 下")
    return FFMPEG


def decode(path: str | Path, sr: int = 16000, mono: bool = True) -> np.ndarray:
    """解码为 float32 数组，返回形状 (n, ch)。"""
    ff = _require_ffmpeg()
    cmd = [ff, "-v", "error", "-i", str(path), "-f", "f32le", "-ar", str(sr)]
    if mono:
        cmd += ["-ac", "1"]
    cmd.append("-")
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    data = np.frombuffer(raw, dtype=np.float32).copy()
    if mono:
        return data.reshape(-1, 1)
    return data.reshape(-1, 1)


def decode_native(path: str | Path, sr: int | None = None) -> tuple[np.ndarray, int]:
    """按原始采样率解码为单声道 float32，用于最终出片。"""
    if sr is None:
        sr = probe(path)["sample_rate"] or 44100
    ff = _require_ffmpeg()
    cmd = [ff, "-v", "error", "-i", str(path), "-f", "f32le", "-ar", str(sr), "-ac", "1", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).copy().reshape(-1, 1), sr


def probe_media(path: str | Path) -> dict:
    """时长 + 音频参数 + 视频流信息（有没有画面、宽高、帧率）。"""
    info = {"sample_rate": 44100, "channels": 1, "duration": 0.0,
            "has_video": False, "width": 0, "height": 0, "fps": 0.0, "vcodec": ""}
    ffprobe = FFPROBE
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                              "stream=codec_type,codec_name,width,height,r_frame_rate,duration:format=duration",
                              "-of", "json", str(path)],
                             capture_output=True, check=True).stdout
        data = json.loads(out or b"{}")
    except Exception:
        data = {}

    for st in data.get("streams", []):
        if st.get("codec_type") == "audio" and not info.get("audio_seen"):
            info["audio_seen"] = True
            info["sample_rate"] = int(st.get("sample_rate") or 44100)
            info["channels"] = int(st.get("channels") or 1)
            if st.get("duration"):
                info["duration"] = float(st["duration"])
        elif st.get("codec_type") == "video" and not info["has_video"]:
            info["has_video"] = True
            info["width"] = int(st.get("width") or 0)
            info["height"] = int(st.get("height") or 0)
            info["vcodec"] = st.get("codec_name") or ""
            rate = st.get("r_frame_rate") or "0/1"
            try:
                num, den = rate.split("/")
                info["fps"] = round(float(num) / float(den), 3) if float(den) else 0.0
            except Exception:
                info["fps"] = 0.0

    fmt_dur = (data.get("format") or {}).get("duration")
    if fmt_dur and not info["duration"]:
        info["duration"] = float(fmt_dur)
    info.pop("audio_seen", None)
    return info


def probe(path: str | Path) -> dict:
    """读取时长、采样率、声道数。"""
    ff = _require_ffmpeg()
    ffprobe = FFPROBE
    cmd = [ffprobe, "-v", "error", "-select_streams", "a:0",
           "-show_entries", "stream=sample_rate,channels,duration",
           "-of", "json", str(path)]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    info = json.loads(out)["streams"][0]
    return {
        "sample_rate": int(info.get("sample_rate", 16000)),
        "channels": int(info.get("channels", 1)),
        "duration": float(info.get("duration", 0) or 0),
    }


@dataclass
class Segment:
    kind: str            # speech | pause
    start: float
    end: float
    text: str = ""
    deleted: bool = False
    note: str = ""
    tokens: list = None  # [[token, global_start, global_end], ...]
    marker: bool = False  # 切片点：导出时从这里开始新的一条
    flag: str = ""       # filler=口癖已处理 / repeat=疑似重复

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["duration"] = self.duration
        return d


def frame_db(samples: np.ndarray, sr: int, hop_ms: int = 20) -> np.ndarray:
    """按 hop_ms 切帧计算 RMS 电平（dBFS）。"""
    mono = samples.mean(axis=1) if samples.ndim > 1 else samples
    hop = max(1, int(sr * hop_ms / 1000))
    n = len(mono) // hop
    if n == 0:
        return np.array([-90.0])
    frames = mono[: n * hop].reshape(n, hop)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-12)
    # 3 帧中值平滑，压掉单帧毛刺
    if len(db) >= 3:
        pad = np.pad(db, (1, 1), mode="edge")
        db = np.median(np.stack([pad[:-2], pad[1:-1], pad[2:]]), axis=0)
    return db


def auto_threshold(db: np.ndarray) -> float:
    """按底噪与语音峰自动定阈值，省掉用户调参。"""
    p5, p95 = np.percentile(db, 5), np.percentile(db, 95)
    if p95 - p5 < 8:
        thr = p5 + 3.0
    else:
        thr = p5 + 0.35 * (p95 - p5)
    return float(np.clip(round(thr, 1), -55.0, -22.0))


def detect(samples: np.ndarray, sr: int, silence_db: float | None = None,
           min_pause_ms: int = 280, min_speech_ms: int = 160,
           hop_ms: int = 20) -> tuple[list[Segment], float]:
    """检测语段与气口，返回 (段落列表, 实际使用的阈值)。"""
    db = frame_db(samples, sr, hop_ms)
    thr = auto_threshold(db) if silence_db is None else float(silence_db)
    hop = hop_ms / 1000.0
    voiced = db > thr
    total = len(samples) / sr

    # 提取连续有声区
    runs: list[list[float]] = []
    i = 0
    while i < len(voiced):
        if voiced[i]:
            j = i
            while j < len(voiced) and voiced[j]:
                j += 1
            runs.append([i * hop, min(j * hop, total)])
            i = j
        else:
            i += 1

    # 过短的有声段并入邻近静音，避免把气音切成独立语段
    min_speech = min_speech_ms / 1000.0
    merged: list[list[float]] = []
    for r in runs:
        if merged and (r[0] - merged[-1][1] < min_speech):
            merged[-1][1] = r[1]
        elif r[1] - r[0] < min_speech:
            continue
        else:
            merged.append(r)
    if not merged:
        return [], thr

    # 间隔够长才算气口，短间隔交给扩边合并处理
    min_pause = min_pause_ms / 1000.0
    segs: list[Segment] = []
    prev_end = 0.0
    for st, en in merged:
        if st - prev_end >= min_pause:
            note = "head" if prev_end <= 0.001 else "gap"
            segs.append(Segment("pause", round(prev_end, 3), round(st, 3), note=note))
        segs.append(Segment("speech", round(st, 3), round(en, 3)))
        prev_end = en

    if total - prev_end > 0.02:
        segs.append(Segment("pause", round(prev_end, 3), round(total, 3), note="tail"))
    return segs, thr


SPEECH_PAD_SEC = 0.06  # 每段首尾各外扩 60ms，防止把字头字尾一起切掉


def plan_ranges(segments: list[Segment], keep_pause_ms: int = 250) -> list[tuple[float, float]]:
    """把未删除的语段拼起来。

    两条规则：
    - 段首尾各外扩 SPEECH_PAD_SEC，防止把字头字尾一起切掉
    - 被删除的语段是禁区：外扩不越过它，气口也不跨过它。
      否则删掉的内容会从相邻段的边缘漏回来，听起来就是「没剪干净」。
    """
    kept = [s for s in segments if s.kind == "speech" and not s.deleted]
    if not kept:
        return []

    kept.sort(key=lambda s: s.start)
    merged: list[list[float]] = []
    for s in kept:
        if merged and s.start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], s.end)
        else:
            merged.append([s.start, s.end])

    deleted = [(s.start, s.end) for s in segments
               if s.kind == "speech" and s.deleted]
    total = max((s.end for s in segments), default=0.0)
    cap = max(0.0, keep_pause_ms / 1000.0)
    pad = SPEECH_PAD_SEC
    orig = [list(x) for x in merged]

    for i in range(len(orig)):
        lo = orig[i - 1][1] if i > 0 else 0.0
        for da, db in deleted:
            if db <= orig[i][0] + 1e-6:
                lo = max(lo, db)
        hi = orig[i + 1][0] if i + 1 < len(orig) else total
        for da, db in deleted:
            if da >= orig[i][1] - 1e-6:
                hi = min(hi, da)
        a2 = max(orig[i][0] - pad, lo)
        b2 = min(orig[i][1] + pad, hi)
        merged[i] = [a2, b2] if b2 > a2 else list(orig[i])

    for i in range(len(merged) - 1):
        g0, g1 = merged[i][1], merged[i + 1][0]
        if g1 <= g0:
            continue
        if any(da < g1 - 1e-6 and db > g0 + 1e-6 for da, db in deleted):
            continue  # 这段间隔里有删掉的内容，不保留气口
        half = min(g1 - g0, cap) / 2.0
        merged[i][1] += half
        merged[i + 1][0] -= half

    return [(round(a, 4), round(b, 4)) for a, b in merged]


def apply_ranges(samples: np.ndarray, sr: int, ranges: list[tuple[float, float]],
                 fade_ms: int = 15) -> tuple[np.ndarray, list[dict]]:
    """按区间裁剪并拼接，返回 (新音频, 时间映射表)。"""
    fade = max(1, int(sr * fade_ms / 1000))
    chunks: list[np.ndarray] = []
    mapping: list[dict] = []
    cursor = 0.0
    for a, b in ranges:
        i, j = int(a * sr), int(b * sr)
        chunk = samples[i:j].copy()
        if len(chunk) > fade * 2:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32).reshape(-1, 1)
            chunk[:fade] *= ramp
            chunk[-fade:] *= ramp[::-1]
        chunks.append(chunk)
        dur = len(chunk) / sr
        mapping.append({"new_start": round(cursor, 4), "new_end": round(cursor + dur, 4),
                        "orig_start": round(a, 4), "orig_end": round(b, 4)})
        cursor += dur
    if not chunks:
        return np.zeros((0, samples.shape[1]), dtype=np.float32), mapping
    return np.concatenate(chunks, axis=0), mapping


def map_time(t: float, mapping: list[dict]) -> float:
    """原时间轴 → 剪后时间轴。"""
    if not mapping:
        return t
    for m in mapping:
        if m["orig_start"] <= t <= m["orig_end"]:
            return m["new_start"] + (t - m["orig_start"])
    # 落在被删掉的间隔里：贴到最近端点
    for m in mapping:
        if t < m["orig_start"]:
            return m["new_start"]
    return mapping[-1]["new_end"]


def trim_silence_edges(samples: np.ndarray, sr: int, keep_ms: int = 40) -> np.ndarray:
    """去掉首尾多余静音，保留一点点呼吸感。"""
    db = frame_db(samples, sr)
    thr = auto_threshold(db)
    idx = np.where(db > thr)[0]
    if len(idx) == 0:
        return samples
    hop = int(sr * 0.02)
    keep = int(sr * keep_ms / 1000)
    a = max(0, idx[0] * hop - keep)
    b = min(len(samples), (idx[-1] + 1) * hop + keep)
    return samples[a:b]


def write_wav(path: str | Path, samples: np.ndarray, sr: int) -> None:
    data = np.clip(samples, -1.0, 1.0)
    pcm = (data * 32767.0).astype(np.int16)
    ch = samples.shape[1] if samples.ndim > 1 else 1
    with wave.open(str(path), "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def to_mp3(src: str | Path, dst: str | Path, bitrate: str = "192k") -> None:
    ff = _require_ffmpeg()
    subprocess.run([ff, "-y", "-v", "error", "-i", str(src), "-b:a", bitrate, str(dst)],
                   check=True, capture_output=True)
