"""首次运行：下载 SenseVoice 模型。用法： python -m koubo.setup"""
from __future__ import annotations

import os
import sys
import urllib.request
from pathlib import Path

PRIMARY = ("https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-"
           "zh-en-ja-ko-yue-2024-07-17/resolve/main")
MIRRORS = [
    os.environ.get("KOUBO_MODEL_URL", "").rstrip("/"),
    PRIMARY,
    "https://hf-mirror.com/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main",
]
MIRRORS = [m for m in MIRRORS if m]
FILES = {"model.int8.onnx": 200 * 1024 * 1024, "tokens.txt": 100 * 1024}
DEST = Path(__file__).resolve().parent.parent / "models" / "sensevoice"

NOTICE = """# SenseVoice 模型许可声明

- 模型名称：SenseVoice Small（sherpa-onnx 导出格式）
- 作者：FunAudioLLM / 阿里巴巴（Alibaba Group）
- 许可：FunASR Model Open Source License Agreement v1.1
- 许可全文：https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE
- 权重来源：https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17

按协议第 2.2 条，使用、复制、修改、分发本模型权重时，必须标注来源与作者，
并保留模型名称 "SenseVoice"。请勿删除本文件。
"""


def _write_notice() -> None:
    """在模型旁边留下许可声明，避免二次分发时丢失署名。"""
    path = DEST / "LICENSE.md"
    if not path.exists():
        path.write_text(NOTICE, encoding="utf-8")


def _download(url: str, dest: Path) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=30) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    print(f"\r  {dest.name}  {done/1048576:.1f}/{total/1048576:.1f} MB", end="")
        print()
        return True
    except Exception as e:
        print(f"\n  失败：{e}")
        return False


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    _write_notice()
    for name, min_size in FILES.items():
        dest = DEST / name
        if dest.exists() and dest.stat().st_size >= min_size * 0.5:
            print(f"已存在：{dest}")
            continue
        for base in MIRRORS:
            print(f"下载 {name}  <-  {base}")
            if _download(f"{base}/{name}", dest) and dest.stat().st_size > min_size * 0.5:
                break
            dest.unlink(missing_ok=True)
        else:
            print(f"所有镜像都失败。可以手动下载，放到 {DEST} 目录：")
            for base in MIRRORS:
                print(f"  {base}/{name}")
            print(f"或指定镜像： set KOUBO_MODEL_URL=<镜像根地址> && python -m koubo.setup")
            return 1
    print("模型就绪：", DEST)
    return 0


if __name__ == "__main__":
    sys.exit(main())
