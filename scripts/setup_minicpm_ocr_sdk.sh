#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 建立官方 SDK 两阶段解析环境 + 升级 Paddle 生态到 3.x
#
# 背景：仓库原先锁定 paddlepaddle 2.6.2 / paddleocr 2.7.3，在 Python 3.13 无 wheel。
#       PaddlePaddle 3.3.x 已提供 cp313-win_amd64，PaddleX 3.4.3+ 明确支持 Python 3.13。
#       因此「升级 Paddle 版本」即可，不必降级 Python。
#
# 本脚本另建一个独立的 Python 3.12 venv（官方 SDK 推荐版本），与主后端 3.13 venv 隔离：
#   - paddlepaddle==3.3.1 (CPU) / 或 PADDLE_GPU=1 装 GPU 版
#   - minicpm-ocr[all]  -> paddlex / opencv / shapely / PyMuPDF / paddleocr>=3.0
#   - PP-DocLayoutV3 权重由 SDK 首次运行时自动下载到 <workspace>/models/
#
# 完成后在「设置 → 本地模型引擎」把 MINICPM_OCR_BACKEND 切到 sdk。
# PaddleOCR 回退通道也会自动通过这个环境以子进程方式可用（主 venv 无需装 Paddle）。
# ---------------------------------------------------------------------------
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
WORKSPACE="$(cd "$REPO_ROOT/.." && pwd)"
VENV="$WORKSPACE/.venv-ocr"

# --- 定位 Python 3.12 -------------------------------------------------------
PY312="${PYTHON312_BIN:-}"
if [ -z "$PY312" ]; then
  if command -v py >/dev/null 2>&1 && py -3.12 -c 'import sys' >/dev/null 2>&1; then
    PY312="$(py -3.12 -c 'import sys; print(sys.executable)')"
  elif command -v python3.12 >/dev/null 2>&1; then
    PY312="$(command -v python3.12)"
  elif command -v uv >/dev/null 2>&1; then
    echo "[*] 未找到系统 Python 3.12，用 uv 下载 ..."
    uv python install 3.12
    PY312="$(uv python find 3.12)"
  else
    echo "[!] 需要 Python 3.12（官方 SDK 推荐）。请安装后重跑，或设置 PYTHON312_BIN=/path/to/python.exe" >&2
    exit 1
  fi
fi
echo "[*] Python 3.12 : $PY312"
"$PY312" --version

# --- 创建独立 venv ---------------------------------------------------------
if [ ! -x "$VENV/Scripts/python.exe" ] && [ ! -x "$VENV/bin/python" ]; then
  echo "[*] 创建虚拟环境 $VENV"
  "$PY312" -m venv "$VENV"
fi
if [ -x "$VENV/Scripts/python.exe" ]; then VPY="$VENV/Scripts/python.exe"; else VPY="$VENV/bin/python"; fi
echo "[*] venv python : $VPY"

# --- 安装 Paddle 3.x + 官方 SDK --------------------------------------------
INDEX="${PIP_INDEX_URL:-https://pypi.org/simple}"
echo "[*] 安装 paddlepaddle 3.3.1 与 minicpm-ocr[all]（首次约 1~3 GB，请耐心）..."
"$VPY" -m pip install --disable-pip-version-check --index-url "$INDEX" --upgrade pip
if [ "${PADDLE_GPU:-0}" = "1" ]; then
  PADDLE_INDEX="${PADDLE_INDEX_URL:-https://www.paddlepaddle.org.cn/packages/stable/cu129/}"
  "$VPY" -m pip install --index-url "$PADDLE_INDEX" "paddlepaddle-gpu==3.3.0"
else
  "$VPY" -m pip install --disable-pip-version-check --index-url "$INDEX" "paddlepaddle==3.3.1"
fi
"$VPY" -m pip install --disable-pip-version-check --index-url "$INDEX" "minicpm-ocr[all]>=1.0.6"

# --- 验证 -------------------------------------------------------------------
echo "[*] 验证安装 ..."
"$VPY" - <<'PY'
import importlib
for name in ("paddle", "paddlex", "paddleocr", "minicpmvocr", "cv2", "fitz"):
    try:
        mod = importlib.import_module(name)
        print(f"  {name:14s} OK  {getattr(mod, '__version__', '')}")
    except Exception as exc:
        print(f"  {name:14s} FAIL  {exc}")
PY

echo
echo "[✓] SDK 环境就绪：$VPY"
echo "    下一步：bash scripts/start_minicpm_ocr_local.sh 启动识别服务（:18499）"
echo "    然后在设置里把 MINICPM_OCR_ENABLED=true、MINICPM_OCR_BACKEND=sdk"
