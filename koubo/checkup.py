"""发布前体检：敏感词、字幕可读性、语段残留、结构、响度。

不依赖模型，几秒出结果。定位是「防止白剪」——把会在审核或分发环节
出问题的地方提前挑出来，而不是替用户做决定。
"""
from __future__ import annotations

import re
import subprocess

from . import edit, subtitle, wordlist
from .audio import FFMPEG, plan_ranges

TARGET_LUFS = -14.0      # 抖音 / 视频号 / YouTube 的通用目标
LUFS_TOLERANCE = 3.0
MIN_CUE_SEC = 0.4        # 一条字幕至少显示这么久才看得清
LONG_ONE_TAKE_SEC = 90.0  # 超过这个时长又是一个整条，建议拆

_LOUD_RE = re.compile(r'"input_i"\s*:\s*"?(-?[\d.]+|-inf)"?')

_HINTS = {
    "limit_error": "绝对化表述是平台审核的高压线，换成具体描述（如「续航 8 小时」）",
    "limit_warn": "如果是「最好还是…」这类口语用法可以忽略；广告语境建议改掉",
    "divert": "视频里出现站外导流信息，多数平台会直接限流",
    "risk": "医疗、金融类承诺需要资质，没有就改掉",
}


def _mapping(segments, keep_pause_ms):
    """只算时间映射，不真的裁音频。"""
    ranges = plan_ranges(segments, keep_pause_ms)
    out, cursor = [], 0.0
    for a, b in ranges:
        dur = b - a
        out.append({"new_start": round(cursor, 4), "new_end": round(cursor + dur, 4),
                    "orig_start": a, "orig_end": b})
        cursor += dur
    return out, cursor


def _scan(text: str, table) -> dict:
    """长词优先匹配，避免「加vx」被「加v」重复计数。"""
    low = text.casefold()
    spans: list[tuple[int, int, str]] = []
    for w in sorted(table, key=len, reverse=True):
        key = w.casefold()
        pos = 0
        while True:
            i = low.find(key, pos)
            if i < 0:
                break
            s, e = i, i + len(key)
            if not any(s >= a and e <= b for a, b, _ in spans):
                spans.append((s, e, w))
            pos = i + len(key)

    counts: dict[str, int] = {}
    for _, _, w in spans:
        counts[w] = counts.get(w, 0) + 1
    return counts


def _check_words(kept) -> list[dict]:
    out = []
    for key, label, level, table in wordlist.GROUPS:
        counts: dict[str, int] = {}
        for seg in kept:
            for w, n in _scan(seg.text or "", table).items():
                counts[w] = counts.get(w, 0) + n
        if not counts:
            continue
        shown = "、".join(f"{w}×{n}" if n > 1 else w
                         for w, n in sorted(counts.items(), key=lambda x: -x[1]))
        out.append({
            "level": level, "group": label,
            "title": f"{label}：{shown}",
            "detail": f"共 {sum(counts.values())} 处",
            "hint": _HINTS.get(key, ""),
        })
    return out


def _check_cues(cues, p) -> list[dict]:
    out = []
    if not cues:
        return [{"level": "error", "group": "字幕", "title": "没有任何字幕",
                 "detail": "", "hint": "检查语段是否被全部删除，或识别结果为空"}]

    short = [c for c in cues if c.end - c.start < MIN_CUE_SEC]
    if short:
        out.append({
            "level": "warn", "group": "字幕",
            "title": f"{len(short)} 条字幕显示过短",
            "detail": f"最短 {(min(c.end - c.start for c in short)):.2f}s",
            "hint": "观众来不及看清，可以调大气口保留或把这几段合并",
        })

    wide = [c for c in cues if len(c.text) * p.font_size > p.width * 0.95]
    if wide:
        out.append({
            "level": "warn", "group": "字幕",
            "title": f"{len(wide)} 条字幕可能超出画面",
            "detail": f"最长 {max(len(c.text) for c in wide)} 字 / 字号 {p.font_size}",
            "hint": "把每行字数调小，或缩小字号",
        })
    return out


def _check_segments(kept) -> list[dict]:
    out = []
    repeat = [s for s in kept if s.flag == "repeat"]
    if repeat:
        out.append({
            "level": "warn", "group": "语段",
            "title": f"{len(repeat)} 处疑似重复未处理",
            "detail": "时间：" + "、".join(f"{s.start:.1f}s" for s in repeat[:5]),
            "hint": "确认是口误重说就剪掉其中一句",
        })

    blank = [s for s in kept if not (s.text or "").strip()]
    if blank:
        out.append({
            "level": "warn", "group": "语段",
            "title": f"{len(blank)} 段没有识别出文字",
            "detail": "时间：" + "、".join(f"{s.start:.1f}s" for s in blank[:5]),
            "hint": "可能是纯气音或识别失败，确认后可以剪掉",
        })

    filler = [s for s in kept if s.flag == "filler" and not s.deleted]
    if filler:
        out.append({
            "level": "info", "group": "语段",
            "title": f"{len(filler)} 段切过口癖但仍保留了",
            "detail": "",
            "hint": "如果句首还有残留语气词，可以再跑一次清理口癖",
        })
    return out


def _check_structure(job, kept_sec: float) -> list[dict]:
    out = []
    chunks = len(edit.chunks_by_marker(job.segments))
    if kept_sec > LONG_ONE_TAKE_SEC and chunks <= 1:
        out.append({
            "level": "warn", "group": "结构",
            "title": f"成片 {kept_sec:.0f}s，但只有一个整条",
            "detail": "",
            "hint": "短视频平台建议拆条：在合适位置打切片点，导出会按点分成多条",
        })
    if kept_sec < 8:
        out.append({
            "level": "info", "group": "结构",
            "title": f"成片只有 {kept_sec:.1f}s",
            "detail": "",
            "hint": "确认是否误删了大量语段",
        })
    return out


def _check_edges(job, kept) -> list[dict]:
    total = job.info.get("duration") or 0
    if not kept or not total:
        return []
    lead = min(s.start for s in kept)
    tail = total - max(s.end for s in kept)
    out = []
    if lead > 1.5:
        out.append({"level": "info", "group": "首尾",
                    "title": f"开头有 {lead:.1f}s 静音", "detail": "",
                    "hint": "导出时不会包含这段，一般不用处理"})
    if tail > 1.5:
        out.append({"level": "info", "group": "首尾",
                    "title": f"结尾有 {tail:.1f}s 静音", "detail": "",
                    "hint": "导出时不会包含这段"})
    return out


def measure_lufs(path) -> float | None:
    """用 EBU R128 测整条音频的响度（integrated）。"""
    cmd = [FFMPEG, "-hide_banner", "-nostats", "-i", str(path), "-vn",
           "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
           "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    except Exception:
        return None
    m = _LOUD_RE.search(r.stderr or "")
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _check_loudness(job) -> list[dict]:
    lufs = measure_lufs(job.src)
    if lufs is None:
        return [{"level": "info", "group": "响度", "title": "响度检测失败",
                 "detail": "", "hint": "不影响导出，可以忽略"}]

    diff = lufs - TARGET_LUFS
    if abs(diff) <= LUFS_TOLERANCE:
        return [{"level": "ok", "group": "响度",
                 "title": f"{lufs:.1f} LUFS，接近平台推荐值",
                 "detail": f"目标 {TARGET_LUFS:g} LUFS",
                 "hint": "响度正常，不用处理"}]
    if diff < 0:
        return [{"level": "warn", "group": "响度",
                 "title": f"{lufs:.1f} LUFS，偏轻 {abs(diff):.1f} dB",
                 "detail": "平台会把偏轻的音频整体提上来，动态被压扁",
                 "hint": "导出前归一化到 -14 LUFS 会更好"}]
    return [{"level": "warn", "group": "响度",
             "title": f"{lufs:.1f} LUFS，偏响 {diff:.1f} dB",
             "detail": "平台会做压限，人声可能失真",
             "hint": "建议降到 -14 LUFS 左右"}]


def run(job) -> dict:
    """对当前任务做一次体检，返回分数 + 问题清单。"""
    p = job.params
    speech = [s for s in job.segments if s.kind == "speech"]
    kept = [s for s in speech if not s.deleted]

    mapping, kept_sec = _mapping(job.segments, p.keep_pause_ms)
    cues = subtitle.build_cues(kept, mapping, max_chars=p.max_chars) if kept else []

    items: list[dict] = []
    items += _check_words(kept)
    items += _check_cues(cues, p)
    items += _check_segments(kept)
    items += _check_structure(job, kept_sec)
    items += _check_edges(job, kept)
    items += _check_loudness(job)

    deduct = {"error": 12, "warn": 4, "info": 0, "ok": 0}
    score = max(0, 100 - sum(deduct.get(i["level"], 0) for i in items))

    order = {"error": 0, "warn": 1, "info": 2, "ok": 3}
    items.sort(key=lambda i: order.get(i["level"], 9))

    return {
        "score": score,
        "items": items,
        "stats": {
            "kept_sec": round(kept_sec, 1),
            "cues": len(cues),
            "chunks": len(edit.chunks_by_marker(job.segments)),
            "speech_kept": len(kept),
        },
    }
