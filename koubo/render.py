"""成片合成：封面图/背景视频 + 音频 + 烧字幕。"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .audio import FFMPEG, ffmpeg_exists

ENCODERS = {
    "auto": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"],
    "libx264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"],
    "amd": ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", "20", "-qp_p", "22"],
}


def _ass_path_for_filter(p: Path) -> str:
    return str(p).replace("\\", "/").replace(":", "\\:")


def available_encoders() -> list[str]:
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    except Exception:
        return ["libx264"]
    names = ["libx264"]
    if "h264_amf" in out:
        names.append("amd")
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


ENCODERS_VIDEO = {
    # 硬编：快，画质够用，适合口播
    "fast": ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
             "-qp_i", "20", "-qp_p", "22"],
    # 软编：慢，画质更好
    "best": ["-c:v", "libx264", "-preset", "medium", "-crf", "18"],
}

# 换电脑时要能自动选到那台机器支持的硬编（NVIDIA / AMD / Intel）
HW_ENCODERS = [
    ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "20"]),
    ("h264_amf", ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
                  "-qp_i", "20", "-qp_p", "22"]),
    ("h264_qsv", ["-c:v", "h264_qsv", "-global_quality", "20"]),
]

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


def hw_encoder() -> list[str] | None:
    """挑当前机器真正能用的硬件编码器（光看列表不够，得实跑一帧验证）。"""
    caps = _caps()
    for name, args in HW_ENCODERS:
        if name not in caps:
            continue
        test = [FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                "color=c=black:s=256x256:r=10", "-frames:v", "1",
                *args, "-f", "null", "-"]
        try:
            if subprocess.run(test, capture_output=True).returncode == 0:
                return list(args)
        except Exception:
            continue
    return None


def pick_encoder(quality: str) -> list[str]:
    if quality == "best":
        return list(ENCODERS_VIDEO["best"])
    return hw_encoder() or list(ENCODERS_VIDEO["best"])


def _select_expr(ranges: list[tuple[float, float]]) -> str:
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in ranges)


def cut_video(src: str | Path, ranges: list[tuple[float, float]], out: str | Path,
              subs_ass: str | Path | None = None, quality: str = "fast",
              fps: float = 0.0, scale: str | None = None) -> None:
    """按原时间轴的保留区间直剪原视频，画面与声音同一次筛选，天然同步。

    ranges: [(原始开始秒, 原始结束秒), ...]
    """
    src, out = Path(src), Path(out)
    enc = pick_encoder(quality)

    expr = _select_expr(ranges)
    vf = f"[0:v]select='{expr}',setpts=N/(FRAME_RATE*TB)"
    if scale:
        vf += f",scale={scale}"
    vf += ",format=yuv420p"
    if subs_ass:
        vf += f",ass='{_ass_path_for_filter(Path(subs_ass))}'"
    vf += "[v]"

    af = f"[0:a]aselect='{expr}',asetpts=N/SR/TB[a]"

    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src),
           "-filter_complex", f"{vf};{af}",
           "-map", "[v]", "-map", "[a]",
           *enc, "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart"]
    if fps:
        cmd += ["-r", f"{fps:g}"]
    cmd.append(str(out))
    subprocess.run(cmd, check=True, capture_output=True)
