#!/usr/bin/env bash
#
# 道至 · 票据台账 — 本地开发启动脚本（纯前后端，无 Docker）
#
# 后端: FastAPI + SQLite（零配置，首次启动自动建表）
# 前端: Vite dev server
#
# 用法:
#   ./scripts/dev.sh                    # 默认 18080 / 15173
#   BACKEND_PORT=18081 ./scripts/dev.sh # 换后端端口
#
# 依赖: 后端 venv 已装 backend/requirements.txt，前端已 npm install

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

GREEN='\033[0;32m'; RED='\033[0;31m'; CYAN='\033[0;36m'; NC='\033[0m'

BACKEND_PORT="${BACKEND_PORT:-18080}"
FRONTEND_PORT="${FRONTEND_PORT:-15173}"
PYTHON_BIN="${PYTHON_BIN:-}"
DB_PATH="${DB_PATH:-./invoice_dev.db}"

# ---- 解析 Python 解释器（优先项目根 venv） -------------------------------
if [ -z "$PYTHON_BIN" ]; then
  for candidate in \
    "$ROOT/../.venv/bin/python" \
    "$ROOT/../.venv/Scripts/python.exe" \
    "$ROOT/.venv/bin/python" \
    "$ROOT/.venv/Scripts/python.exe"; do
    if [ -x "$candidate" ]; then PYTHON_BIN="$candidate"; break; fi
  done
fi
if [ -z "$PYTHON_BIN" ]; then
  if command -v python3 >/dev/null 2>&1; then PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then PYTHON_BIN="python"
  else
    echo -e "${RED}[!] 未找到 Python，请先创建虚拟环境并安装 backend/requirements.txt${NC}" >&2
    exit 1
  fi
fi

if [ ! -d "$ROOT/frontend/node_modules" ]; then
  echo -e "${RED}[!] 前端依赖未安装，请先执行: cd frontend && npm install${NC}" >&2
  exit 1
fi

# ---- 端口占用检查 ---------------------------------------------------------
port_busy() {
  if command -v lsof >/dev/null 2>&1; then
    lsof -i :"$1" >/dev/null 2>&1
  else
    "$PYTHON_BIN" - "$1" <<'PY'
import socket, sys
s = socket.socket()
s.settimeout(0.4)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PY
  fi
}

if port_busy "$BACKEND_PORT"; then
  echo -e "${RED}[!] 端口 $BACKEND_PORT 已被占用（可能是已在运行的后端）${NC}" >&2
  exit 1
fi
if port_busy "$FRONTEND_PORT"; then
  echo -e "${RED}[!] 端口 $FRONTEND_PORT 已被占用（可能是已运行的 Vite）${NC}" >&2
  exit 1
fi

# ---- 启动后端 -------------------------------------------------------------
export DATABASE_URL="sqlite+aiosqlite:///${DB_PATH}"
export DEBUG="${DEBUG:-false}"
export PYTHONPATH="$ROOT/packages/invoice-core/src${PYTHONPATH:+:$PYTHONPATH}"

echo -e "${CYAN}[*] 启动后端 http://127.0.0.1:$BACKEND_PORT${NC}"
(
  cd "$ROOT/backend"
  exec "$PYTHON_BIN" -m uvicorn app.main:app --host 127.0.0.1 --port "$BACKEND_PORT"
) &
BACKEND_PID=$!

cleanup() {
  echo
  echo -e "${CYAN}[*] 关闭服务…${NC}"
  kill "$BACKEND_PID" 2>/dev/null || true
  [ -n "${FRONTEND_PID:-}" ] && kill "$FRONTEND_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# ---- 等后端就绪 -----------------------------------------------------------
for i in $(seq 1 40); do
  if "$PYTHON_BIN" - "$BACKEND_PORT" <<'PY'
import socket, sys
s = socket.socket(); s.settimeout(0.4)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PY
  then
    echo -e "${GREEN}[+] 后端就绪${NC}"
    break
  fi
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo -e "${RED}[!] 后端启动失败，请查看上方日志${NC}" >&2
    exit 1
  fi
  sleep 0.5
done

# ---- 启动前端 -------------------------------------------------------------
echo -e "${CYAN}[*] 启动前端 http://127.0.0.1:$FRONTEND_PORT${NC}"
(
  cd "$ROOT/frontend"
  VITE_API_URL="http://127.0.0.1:$BACKEND_PORT" exec npm run dev
) &
FRONTEND_PID=$!

echo
echo -e "${GREEN}────────────────────────────────────────────${NC}"
echo -e "  台账工作台  http://127.0.0.1:$FRONTEND_PORT"
echo -e "  API 文档    http://127.0.0.1:$BACKEND_PORT/docs"
echo -e "  健康检查    http://127.0.0.1:$BACKEND_PORT/api/health"
echo -e "${GREEN}────────────────────────────────────────────${NC}"
echo "  按 Ctrl+C 停止"

wait
