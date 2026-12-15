"""语段编辑：拆分、合并、微调时间、切片点。"""
from __future__ import annotations

import copy
from dataclasses import replace

from .audio import Segment

MIN_SEG = 0.12   # 单个语段最短时长，防止切出碎片


def _speech_index(segments: list[Segment], start_from: int) -> int | None:
    for i in range(start_from, len(segments)):
        if segments[i].kind == "speech":
            return i
    return None


def _text_cut_index(seg: Segment, at: float) -> int:
    """用 token 时间戳定位"这个时间点读到第几个字"，失败就按时间比例。"""
    text = seg.text or ""
    if not text:
        return 0
    tokens = seg.tokens or []
    if tokens:
        acc = 0
        for tok, ts in tokens:
            if ts >= at:
                return max(0, min(acc, len(text)))
            acc += len(tok)
    ratio = (at - seg.start) / max(1e-6, seg.end - seg.start)
    return max(0, min(len(text), int(round(len(text) * ratio))))


def split_at(segments: list[Segment], index: int, at: float) -> int:
    """在 at 处把某段语音拆成两段，返回右半段的新下标。"""
    if not (0 <= index < len(segments)):
        raise ValueError("语段不存在")
    seg = segments[index]
    if seg.kind != "speech":
        raise ValueError("只能拆分语音语段")
    if not (seg.start + MIN_SEG < at < seg.end - MIN_SEG):
        raise ValueError(f"拆分点需在 {seg.start + MIN_SEG:.2f}~{seg.end - MIN_SEG:.2f} 秒之间")

    text = seg.text or ""
    cut = _text_cut_index(seg, at)
    cut = max(0, min(len(text), cut))
    left_text, right_text = text[:cut].strip(), text[cut:].strip()

    left_tokens = [[t, ts] for t, ts in (seg.tokens or []) if ts < at]
    right_tokens = [[t, ts] for t, ts in (seg.tokens or []) if ts >= at]

    left = replace(seg, start=seg.start, end=at, text=left_text if cut else text,
                   tokens=left_tokens)
    right = copy.copy(seg)
    right.start, right.end = at, seg.end
    right.text = right_text
    right.tokens = right_tokens
    right.marker = False
    right.deleted = False

    if not left_text:
        left.text = text if not right_text else ""
    if not right_text:
        right.text = ""

    segments[index] = left
    segments.insert(index + 1, right)
    return index + 1


def merge_next(segments: list[Segment], index: int) -> None:
    """把当前段与下一段语音合并，中间的气口一并吞掉。"""
    if not (0 <= index < len(segments)):
        raise ValueError("语段不存在")
    seg = segments[index]
    if seg.kind != "speech":
        raise ValueError("只能合并语音语段")
    nxt = _speech_index(segments, index + 1)
    if nxt is None:
        raise ValueError("后面没有可合并的语段")

    other = segments[nxt]
    seg.end = max(seg.end, other.end)
    seg.text = "".join(x for x in (seg.text or "", other.text or "") if x)
    seg.tokens = list(seg.tokens or []) + list(other.tokens or [])
    seg.deleted = seg.deleted and other.deleted
    del segments[nxt]


def adjust(segments: list[Segment], index: int, start: float | None = None,
           end: float | None = None) -> None:
    """微调语段起止时间（原时间轴，单位秒）。"""
    if not (0 <= index < len(segments)):
        raise ValueError("语段不存在")
    seg = segments[index]
    if seg.kind != "speech":
        raise ValueError("只能调整语音语段")

    new_start = seg.start if start is None else max(0.0, float(start))
    new_end = seg.end if end is None else float(end)
    if new_end - new_start < MIN_SEG:
        raise ValueError(f"语段至少要 {MIN_SEG:.2f} 秒")

    # 不越过相邻语段，避免时间轴交叉
    prev_end = 0.0
    for s in segments[:index]:
        if s.kind == "speech":
            prev_end = max(prev_end, s.end)
    next_start = None
    for s in segments[index + 1:]:
        if s.kind == "speech":
            next_start = s.start
            break
    if new_start < prev_end:
        raise ValueError(f"开始时间不能早于前一段结束（{prev_end:.2f}s）")
    if next_start is not None and new_end > next_start:
        raise ValueError(f"结束时间不能晚于下一段开始（{next_start:.2f}s）")

    seg.start, seg.end = round(new_start, 3), round(new_end, 3)


def toggle_marker(segments: list[Segment], index: int) -> bool:
    """在语段上打/取消切片点，导出时按切片点拆成多条。"""
    if not (0 <= index < len(segments)):
        raise ValueError("语段不存在")
    seg = segments[index]
    if seg.kind != "speech":
        raise ValueError("切片点只能打在语音语段上")
    seg.marker = not seg.marker
    return seg.marker


def chunks_by_marker(segments: list[Segment]) -> list[list[Segment]]:
    """按切片点切分语段列表。"""
    groups: list[list[Segment]] = []
    current: list[Segment] = []
    for seg in segments:
        if seg.kind != "speech":
            continue
        if seg.marker and current:
            groups.append(current)
            current = []
        current.append(seg)
    if current:
        groups.append(current)
    return groups
