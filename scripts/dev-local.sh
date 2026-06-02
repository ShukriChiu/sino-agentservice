#!/usr/bin/env bash
# 本地启动 sino-agentservice（取消代理，避免 SOCKS/httpx 启动失败）
set -euo pipefail
cd "$(dirname "$0")/.."

unset HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy 2>/dev/null || true

echo "→ http://127.0.0.1:8000 (无代理)"
exec uv run fastapi dev app/main.py --host 127.0.0.1 --port 8000
