# Stage 1: 构建前端
FROM node:20-slim AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python 后端 + 运行环境
FROM python:3.12-slim

# 系统依赖：Chromium、Xvfb、x11vnc、noVNC
RUN apt-get update && apt-get install -y --no-install-recommends \
    # 浏览器运行依赖
    chromium chromium-driver \
    # 虚拟显示 + VNC
    xvfb x11vnc \
    # noVNC 依赖
    novnc websockify \
    # 其他
    curl ca-certificates fonts-liberation libnss3 libatk-bridge2.0-0 \
    libdrm2 libxcomposite1 libxdamage1 libxrandr2 libgbm1 libxkbcommon0 \
    libasound2 libpango-1.0-0 libcairo2 libgtk-3-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 安装 Python 依赖（包含 Solver 依赖：patchright, quart, rich）
COPY requirements.txt ./
# 先装 numpy 1.x 并锁定，防止其他包把 numpy 升到 2.x（2.x 要求 X86_V2 指令集，老旧/模拟 CPU 无法运行）
RUN pip install --no-cache-dir 'numpy>=1.26.0,<2.0.0' \
    && pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --force-reinstall --no-deps 'numpy>=1.26.0,<2.0.0' \
    && python -c "import numpy; assert int(numpy.__version__.split('.')[0]) < 2, numpy.__version__"

# 安装 patchright/playwright 浏览器（Solver 使用）
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN playwright install --with-deps chromium

# 安装 camoufox 浏览器（Solver 的 camoufox 模式使用）
RUN python -c "import camoufox" && python -m camoufox fetch

# 复制后端代码
ARG APP_VERSION=dev
COPY . .
# 注入版本号
RUN echo "__version__ = \"${APP_VERSION}\"" > core/version.py
# 不需要 .venv 和 frontend 源码
RUN rm -rf .venv frontend

# 复制前端构建产物
COPY --from=frontend-builder /app/static ./static

# 启动脚本
COPY docker-entrypoint.sh /docker-entrypoint.sh
RUN chmod +x /docker-entrypoint.sh

# APP_PASSWORD / APP_SECRET: 生产部署务必通过 -e 设置
# 不设置 APP_PASSWORD 则无密码保护（仅适用于本地调试）
ENV APP_PASSWORD=""
ENV APP_SECRET=""

EXPOSE 8000 6080 8889

ENTRYPOINT ["/docker-entrypoint.sh"]
