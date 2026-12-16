"""启动引导：检查环境、装依赖、下模型、起服务。

所有提示文字放在 Python 里（UTF-8），避免 .bat 因编码问题解析错乱。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
VENV_PY = VENV / "Scripts" / "python.exe" if os.name == "nt" else VENV / "bin" / "python"
EMBED_PY = ROOT / "python" / "python.exe"
MODEL = ROOT / "models" / "sensevoice" / "model.int8.onnx"
PORT = 8765
URL = f"http://127.0.0.1:{PORT}"
DEPS = ("sherpa_onnx", "fastapi", "uvicorn", "numpy", "multipart")

# 依次尝试：国内镜像优先（国内用户几乎秒装），最后回落官方源
PIP_INDEXES = [
    ("https://mirrors.aliyun.com/pypi/simple/", "mirrors.aliyun.com"),
    ("https://pypi.tuna.tsinghua.edu.cn/simple", "pypi.tuna.tsinghua.edu.cn"),
    ("", ""),
]


def is_portable() -> bool:
    """绿色包模式：用包里自带的嵌入式 Python。"""
    try:
        return EMBED_PY.exists() and Path(sys.executable).resolve() == EMBED_PY.resolve()
    except Exception:
        return False


def has_ffmpeg() -> bool:
    if shutil.which("ffmpeg"):
        return True
    for name in ("ffmpeg.exe", "ffmpeg"):
        if (ROOT / "ffmpeg" / name).exists():
            return True
    return False

LINE = "=" * 46


def _utf8_console() -> None:
    if os.name == "nt":
        try:
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def info(msg: str = "") -> None:
    print(msg, flush=True)


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], cwd=str(ROOT), **kw)


def deps_ok(py: Path) -> bool:
    code = "import " + ", ".join(DEPS)
    return run([py, "-c", code], capture_output=True).returncode == 0


def venv_ok() -> bool:
    if not VENV_PY.exists():
        return False
    return run([VENV_PY, "-c", "import sys"], capture_output=True).returncode == 0


def pip_install(packages: list[str]) -> bool:
    """按镜像顺序装依赖，任何一个源成功就返回。"""
    for index_url, host in PIP_INDEXES:
        cmd = [VENV_PY, "-m", "pip", "install", *packages, "-q"]
        if index_url:
            cmd += ["-i", index_url, "--trusted-host", host]
            info(f"       使用镜像 {host}")
        else:
            info("       使用官方 PyPI")
        if run(cmd).returncode == 0:
            return True
    return False


def make_venv() -> bool:
    uv = shutil.which("uv")
    if uv:
        info("[1/5] 创建虚拟环境（uv）...")
        run([uv, "venv", str(VENV), "--python", "3.10"], capture_output=True)
    if not VENV_PY.exists():
        info("[1/5] 创建虚拟环境（venv）...")
        run([sys.executable, "-m", "venv", str(VENV)], capture_output=True)
    return VENV_PY.exists()


def port_busy() -> bool:
    with socket.socket() as s:
        s.settimeout(0.6)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def main() -> int:
    _utf8_console()
    no_browser = any(a.lower() in ("nobrowser", "--no-browser") for a in sys.argv[1:])
    portable = is_portable()

    info(LINE)
    info("   口播流水线  |  气口剪除 + 识别 + 字幕 + 出片")
    info(LINE)
    info()

    if sys.version_info < (3, 9):
        info(f"[错误] 当前 Python {sys.version.split()[0]} 太旧，需要 3.10 及以上。")
        return 1

    if portable:
        py = EMBED_PY
        info("[1/5] 绿色包内置环境")
        if not deps_ok(py):
            info("[错误] 绿色包里的依赖不完整（可能被杀毒软件拦截或复制不完整）。")
            info("       请重新解压整个文件夹后再试。")
            return 1
        info("[2/5] 依赖就绪")
    else:
        if VENV_PY.exists() and not venv_ok():
            info("[修复] 虚拟环境已失效（可能移动过目录），正在重建...")
            shutil.rmtree(VENV, ignore_errors=True)
        if not VENV_PY.exists() and not make_venv():
            info("[错误] 虚拟环境创建失败，请确认 Python 安装完整。")
            return 1
        if venv_ok():
            info("[1/5] 虚拟环境就绪")

        if not deps_ok(VENV_PY):
            info("[2/5] 安装依赖（首次较慢，约几分钟）...")
            run([VENV_PY, "-m", "pip", "install", "-U", "pip", "-q"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ok = pip_install(["sherpa-onnx", "fastapi", "uvicorn[standard]",
                              "python-multipart", "numpy"])
            if not ok or not deps_ok(VENV_PY):
                info("[错误] 依赖安装失败，请检查网络后重试。可手动执行：")
                info(f'       "{VENV_PY}" -m pip install sherpa-onnx fastapi uvicorn python-multipart numpy')
                return 1
        info("[2/5] 依赖就绪")
        py = VENV_PY

    # 3. 模型
    if not MODEL.exists():
        info("[3/5] 下载语音模型 SenseVoice（约 230MB，只需一次）...")
        r = run([py, "-m", "koubo.setup"])
        if r.returncode != 0 or not MODEL.exists():
            info("[错误] 模型下载失败，请检查网络后重新运行。")
            return 1
    info("[3/5] 模型就绪")

    # 4. ffmpeg
    if not has_ffmpeg():
        info()
        info("[警告] 未检测到 ffmpeg，导出环节会失败。")
        if os.name == "nt":
            info("       绿色包：把 ffmpeg.exe 和 ffprobe.exe 放进程序目录的 ffmpeg\\ 文件夹")
            info("       已装 Python 环境： winget install Gyan.FFmpeg")
        else:
            info("       把 ffmpeg 和 ffprobe 放进程序目录的 ffmpeg/ 文件夹")
            info("       或系统包管理器安装：")
            info("         Debian/Ubuntu: sudo apt install ffmpeg")
            info("         Fedora/RHEL:   sudo dnf install ffmpeg")
            info("         Arch:          sudo pacman -S ffmpeg")
        info()
        try:
            input("按回车继续（不装 ffmpeg 将无法导出），Ctrl+C 退出...")
        except (KeyboardInterrupt, EOFError):
            return 1
    info("[4/5] ffmpeg 就绪" if has_ffmpeg() else "[4/5] 跳过 ffmpeg")

    # 5. 端口
    if port_busy():
        info()
        info(f"[提示] {PORT} 端口已有服务在运行，直接打开页面。")
        if not no_browser:
            webbrowser.open(URL)
        return 0

    info(f"[5/5] 启动服务： {URL}")
    info()
    info("   · 浏览器会自动打开，没开就手动访问上面的地址")
    info("   · 停止：按 Ctrl+C" + (" 或直接关掉本窗口" if os.name == "nt" else ""))
    info()
    if not no_browser:
        webbrowser.open(URL)

    try:
        return run([py, "-m", "uvicorn", "app:app",
                    "--host", "127.0.0.1", "--port", str(PORT)]).returncode
    except KeyboardInterrupt:
        info()
        info("已停止。")
        return 0


if __name__ == "__main__":
    sys.exit(main())
