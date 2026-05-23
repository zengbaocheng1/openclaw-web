#!/bin/bash
# OpenClaw Web Manager 启动脚本
# 用法: bash start.sh [端口, 默认8765]
#   或: ./start.sh [端口]

cd "$(dirname "$0")"
PORT="${1:-8765}"

# 检查依赖
python3 -c "import fastapi, uvicorn" 2>/dev/null || {
    echo "📦 安装依赖..."
    pip3 install -r requirements.txt --quiet --break-system-packages 2>/dev/null || true
}

# 停止旧进程
OLD_PID=$(pgrep -f "python3.*main.py.*${PORT}" 2>/dev/null)
if [ -n "$OLD_PID" ]; then
    echo "停止旧进程: PID $OLD_PID"
    kill $OLD_PID 2>/dev/null
    sleep 1
fi

echo ""
echo "╔══════════════════════════════════════════╗"
echo "║   🐉 OpenClaw Web Manager               ║"
echo "╚══════════════════════════════════════════╝"
echo ""
echo "  本地访问:  http://127.0.0.1:${PORT}"
echo "  局域网访问: http://$(hostname -I 2>/dev/null | awk '{print $1}' || echo '未知'):${PORT}"
echo ""

python3 main.py "$PORT"