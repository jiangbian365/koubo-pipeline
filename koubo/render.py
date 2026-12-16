"""成片合成：封面图/背景视频 + 音频 + 烧字幕。"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .audio import FFMPEG

IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")

# 软编保底：任何机器都能跑
SOFT_FAST = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
SOFT_BEST = ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]

ENCODERS = {"auto": SOFT_FAST, "libx264": SOFT_FAST}
if IS_WINDOWS:
    ENCODERS["amd"] = ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
                       "-qp_i", "20", "-qp_p", "22"]


def _ass_path_for_filter(p: Path) -> str:
    return str(p).replace("\\", "/").replace(":", "\\:")


def available_encoders() -> list[str]:
    """ffmpeg 里编译进来的编码器（只列能力，不验证硬件）。"""
    names = ["libx264"]
    caps = _caps()
    for hw in _hw_candidates():
        if hw.name in caps and hw.name not in names:
            names.append(hw.name)
    return names


def compose_mp4(audio: str | Path, subs_ass: str | Path | None, out: str | Path,
                cover: str | Path | None = None, bg_video: str | Path | None = None,
                width: int = 1080, height: int = 1920, fps: int = 30,
                encoder: str = "auto", bg_color: str = "0x101014",
                image_fit: str = "cover") -> None:
    """合成 mp4。cover/bg_video 都没有时用纯色底。"""
    audio, out = Path(audio), Path(out)
    enc = ENCODERS.get(encoder) or ENCODERS["libx264"]

    if cover:
        scale = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                 f"crop={width}:{height}") if image_fit == "cover" else (
                 f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                 f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={bg_color}")
        inputs = ["-loop", "1", "-framerate", str(fps), "-i", str(cover), "-i", str(audio)]
        base = f"[0:v]{scale},fps={fps},format=yuv420p"
    elif bg_video:
        inputs = ["-stream_loop", "-1", "-i", str(bg_video), "-i", str(audio)]
        base = (f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},fps={fps},format=yuv420p")
    else:
        inputs = ["-f", "lavfi", "-i", f"color=c={bg_color}:s={width}x{height}:r={fps}",
                  "-i", str(audio)]
        base = "[0:v]format=yuv420p"

    if subs_ass:
        vf = f"{base},ass='{_ass_path_for_filter(Path(subs_ass))}'[v]"
    else:
        vf = f"{base}[v]"

    cmd = [FFMPEG, "-y", "-v", "error", *inputs,
           "-filter_complex", vf,
           "-map", "[v]", "-map", "1:a",
           *enc, "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k",
           "-shortest", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)


def make_thumbnail(video: str | Path, out: str | Path, at: float = 1.0,
                   width: int = 480) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", str(at), "-i", str(video),
                    "-frames:v", "1", "-vf", f"scale={width}:-2", str(out)],
                   check=True, capture_output=True)


# ---------- 硬件编码探测 ----------

@dataclass(frozen=True)
class HwEncoder:
    """一个候选硬件编码器：设备参数 + 编码参数 + 帧上传滤镜。

    不同平台 / 不同 ffmpeg 版本参数差异很大，所以只当候选，实跑一帧验证过才算数。
    """
    name: str
    args: tuple
    input_args: tuple = ()   # 放在 -i 之前的全局参数（如 -vaapi_device）
    vf_tail: str = ""        # 接在滤镜链末尾（如 format=nv12,hwupload）


def _vaapi_device() -> str | None:
    """Linux 上找 VAAPI 渲染节点：AMD 与 Intel 核显都走这条路。"""
    if not IS_LINUX:
        return None
    try:
        nodes = sorted(Path("/dev/dri").glob("renderD*"))
    except Exception:
        return None
    if not nodes:
        return None
    for p in nodes:
        if os.access(p, os.R_OK | os.W_OK):
            return str(p)
    return str(nodes[0])


def has_vaapi() -> bool:
    return _vaapi_device() is not None


def _hw_candidates() -> list[HwEncoder]:
    """按平台列出候选，顺序即优先级。"""
    out = [
        HwEncoder("h264_nvenc",
                  ("-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "20")),
    ]
    if IS_WINDOWS:
        out.append(HwEncoder("h264_amf",
                             ("-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
                              "-qp_i", "20", "-qp_p", "22")))
        out.append(HwEncoder("h264_qsv",
                             ("-c:v", "h264_qsv", "-global_quality", "20")))
    elif IS_LINUX:
        dev = _vaapi_device()
        if dev:
            # 新版 ffmpeg 要显式 rc_mode，旧版不认这个参数；两套都当候选，实跑决定
            out.append(HwEncoder("h264_vaapi",
                                 ("-c:v", "h264_vaapi", "-rc_mode", "CQP", "-qp", "20"),
                                 input_args=("-vaapi_device", dev),
                                 vf_tail="format=nv12,hwupload"))
            out.append(HwEncoder("h264_vaapi",
                                 ("-c:v", "h264_vaapi", "-qp", "20"),
                                 input_args=("-vaapi_device", dev),
                                 vf_tail="format=nv12,hwupload"))
    return out


_CAPS: str | None = None


def _caps() -> str:
    global _CAPS
    if _CAPS is None:
        try:
            _CAPS = subprocess.run([FFMPEG, "-hide_banner", "-encoders"],
                                   capture_output=True, text=True).stdout or ""
        except Exception:
            _CAPS = ""
    return _CAPS


_UNPROBED = object()
_HW_CACHE: object = _UNPROBED


def hw_encoder() -> HwEncoder | None:
    """挑当前机器真正能用的硬件编码器。

    光看 `ffmpeg -encoders` 列表不够——编码器编进去了，不代表这台机器的显卡能用。
    所以每个候选用 256x256 黑帧实跑一帧，跑通了才算。
    """
    global _HW_CACHE
    if _HW_CACHE is not _UNPROBED:
        return _HW_CACHE  # type: ignore[return-value]

    caps = _caps()
    for hw in _hw_candidates():
        if hw.name not in caps:
            continue
        cmd = [FFMPEG, "-v", "error", *hw.input_args,
               "-f", "lavfi", "-i", "color=c=black:s=256x256:r=10",
               "-frames:v", "1"]
        if hw.vf_tail:
            cmd += ["-vf", hw.vf_tail]
        cmd += [*hw.args, "-f", "null", "-"]
        try:
            if subprocess.run(cmd, capture_output=True).returncode == 0:
                _HW_CACHE = hw
                return hw
        except Exception:
            continue

    _HW_CACHE = None
    return None


def _select_expr(ranges: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in ranges)


def cut_video(src: str | Path, ranges: list[tuple[float, float]], out: str | Path,
              subs_ass: str | Path | None = None, quality: str = "fast",
              fps: float = 0.0, scale: str | None = None) -> None:
    """按原时间轴的保留区间直剪原视频，画面与声音同一次筛选，天然同步。

    ranges: [(原始开始秒, 原始结束秒), ...]
    """
    src, out = Path(src), Path(out)
    hw = hw_encoder() if quality != "best" else None

    expr = _select_expr(ranges)
    vf = f"[0:v]select='{expr}',setpts=N/(FRAME_RATE*TB)"
    if scale:
        vf += f",scale={scale}"
    vf += ",format=yuv420p"
    if subs_ass:
        # 字幕必须先在 CPU 上烧进去，再上传到显卡（VAAPI 不能跑 libass）
        vf += f",ass='{_ass_path_for_filter(Path(subs_ass))}'"
    if hw and hw.vf_tail:
        vf += f",{hw.vf_tail}"
    vf += "[v]"

    af = f"[0:a]aselect='{expr}',asetpts=N/SR/TB[a]"

    cmd = [FFMPEG, "-y", "-v", "error", *(hw.input_args if hw else ()), "-i", str(src),
           "-filter_complex", f"{vf};{af}",
           "-map", "[v]", "-map", "[a]"]
    if hw:
        cmd += list(hw.args)
    else:
        cmd += (SOFT_BEST if quality == "best" else SOFT_FAST)
        cmd += ["-pix_fmt", "yuv420p"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    if fps:
        cmd += ["-r", f"{fps:g}"]
    cmd.append(str(out))
    subprocess.run(cmd, check=True, capture_output=True)
