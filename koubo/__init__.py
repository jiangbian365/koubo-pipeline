"""口播流水线：气口剪除 → 识别 → 字幕 → 出片。"""
import os

__version__ = "0.1.0"

# Linux 上没有雅黑，用思源黑体（多数发行版的 fonts-noto-cjk 自带）
DEFAULT_FONT = "Microsoft YaHei" if os.name == "nt" else "Noto Sans CJK SC"
