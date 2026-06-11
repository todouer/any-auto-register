#!/bin/bash
set -e

if [ -z "$APP_PASSWORD" ]; then
    echo "[SECURITY] 警告: 未设置 APP_PASSWORD，Web 管理界面将无需密码即可访问！"
    echo "[SECURITY] 生产部署请务必设置: APP_PASSWORD 和 APP_SECRET"
fi

if [ -n "$APP_PASSWORD" ] && [ -z "$APP_SECRET" ]; then
    echo "[SECURITY] 提示: 建议同时设置 APP_SECRET（随机长字符串）以增强会话令牌安全性"
fi

# 启动虚拟显示
Xvfb :99 -screen 0 1280x800x24 -nolisten tcp &
export DISPLAY=:99

# 等待 Xvfb 就绪
sleep 1

# 启动 x11vnc（无密码，仅本地 VNC）
if [ -n "$VNC_PASSWORD" ]; then
    x11vnc -display :99 -rfbauth <(x11vnc -storepasswd "$VNC_PASSWORD" /tmp/vncpass && echo /tmp/vncpass) -forever -shared &
else
    x11vnc -display :99 -nopw -forever -shared &
fi

# 启动 noVNC（端口 6080 -> VNC 5900）
websockify --web=/usr/share/novnc 6080 localhost:5900 &

# 启动 FastAPI 后端
exec uvicorn main:app --host 0.0.0.0 --port 8000
