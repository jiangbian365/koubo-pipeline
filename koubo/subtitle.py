"""字幕：断句成条、时间对齐、导出 SRT / ASS。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import DEFAULT_FONT
from .audio import Segment, map_time

PUNCT_HEAVY = "。！？；…"
PUNCT_LIGHT = "，、：,;"
TRAIL = PUNCT_HEAVY + PUNCT_LIGHT


@dataclass
class Cue:
    start: float
    end: float
    text: str


def _chunk_text(text: str, max_chars: int) -> list[tuple[int, int]]:
    """按字数切分，优先在标点处断开，返回字符区间列表。"""
    n = len(text)
    if n <= max_chars:
        return [(0, n)]
    spans: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if n - i <= max_chars:
            spans.append((i, n))
            break
        window_end = min(n, i + max_chars)
        cut = -1
        for pos in range(window_end, i + max_chars // 2, -1):
            if text[pos - 1] in PUNCT_HEAVY:
                cut = pos
                break
        if cut < 0:
            for pos in range(window_end, i + max_chars // 2, -1):
                if text[pos - 1] in PUNCT_LIGHT:
                    cut = pos
                    break
        if cut < 0:
            cut = window_end
        spans.append((i, cut))
        i = cut
    return spans


def _has_words(text: str) -> bool:
    """过滤掉只剩标点/空白的识别碎片。"""
    return any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in text)


def build_cues(segments: list[Segment], mapping: list[dict], max_chars: int = 18,
               min_dur: float = 0.45) -> list[Cue]:
    """把识别结果转成字幕条，时间映射到剪后的时间轴。"""
    cues: list[Cue] = []
    for seg in segments:
        if seg.kind != "speech" or seg.deleted:
            continue
        text = (seg.text or "").strip()
        if not text or not _has_words(text):
            continue
        start = map_time(seg.start, mapping)
        end = map_time(seg.end, mapping)
        if end <= start:
            continue

        spans = _chunk_text(text, max_chars)
        total_chars = sum(b - a for a, b in spans) or 1
        cursor = start
        for idx, (a, b) in enumerate(spans):
            share = (b - a) / total_chars
            stop = end if idx == len(spans) - 1 else cursor + (end - start) * share
            piece = text[a:b].strip()
            if not piece:
                cursor = stop
                continue
            cues.append(Cue(round(cursor, 3), round(stop, 3), piece))
            cursor = stop

    # 保证最短显示时长，且不与下一条重叠
    for i, cue in enumerate(cues):
        limit = cues[i + 1].start if i + 1 < len(cues) else cue.end + min_dur
        if cue.end - cue.start < min_dur:
            cue.end = min(limit, cue.start + min_dur)
        if cue.end <= cue.start:
            cue.end = cue.start + 0.01
    return cues


def _fmt_srt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(cues: list[Cue]) -> str:
    out = []
    for i, c in enumerate(cues, 1):
        out.append(f"{i}\n{_fmt_srt(c.start)} --> {_fmt_srt(c.end)}\n{c.text}\n")
    return "\n".join(out)


def _fmt_ass(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,{bold},0,0,0,100,100,{spacing},0,1,{outline},{shadow},2,{ml},{mr},{mv},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def to_ass(cues: list[Cue], width: int = 1080, height: int = 1920,
           font: str = DEFAULT_FONT, font_size: int = 62, margin_v: int = 210,
           margin_h: int = 60, outline: float = 3.0, shadow: float = 0.0,
           bold: int = 1, spacing: float = 0.5) -> str:
    head = ASS_HEAD.format(w=width, h=height, font=font, size=font_size, bold=bold,
                           spacing=spacing, outline=outline, shadow=shadow,
                           ml=margin_h, mr=margin_h, mv=margin_v)
    lines = []
    for c in cues:
        text = c.text.replace("\n", "\\N")
        lines.append(f"Dialogue: 0,{_fmt_ass(c.start)},{_fmt_ass(c.end)},Default,,0,0,0,,{text}")
    return head + "\n".join(lines) + "\n"


def write_subs(cues: list[Cue], out_dir: Path, stem: str, ass_cfg: dict | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    srt = out_dir / f"{stem}.srt"
    ass = out_dir / f"{stem}.ass"
    srt.write_text(to_srt(cues), encoding="utf-8")
    ass.write_text(to_ass(cues, **(ass_cfg or {})), encoding="utf-8")
    return {"srt": srt, "ass": ass}
