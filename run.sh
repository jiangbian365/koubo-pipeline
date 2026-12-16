#!/usr/bin/env sh
# 口播流水线 · Linux / macOS 启动器
# 用法： ./run.sh            启动并自动打开浏览器
#        ./run.sh nobrowser  只启动服务
set -e
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1; then
    PY=python3
elif command -v python >/dev/null 2>&1; then
    PY=python
else
    echo "未找到 Python 3。请先安装：" >&2
    echo "  Debian/Ubuntu: sudo apt install python3 python3-venv" >&2
    echo "  Fedora/RHEL:   sudo dnf install python3" >&2
    echo "  Arch:          sudo pacman -S python" >&2
    exit 1
fi

exec "$PY" bootstrap.py "$@"
