#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 启动本地 MiniCPM-OCR-Jev GGUF 判卷引擎（forward engine / llama.cpp）
#
# 权重仓库：https://huggingface.co/openbmb/MiniCPM-OCR-Jev-gguf
# 需要两个文件：语言模型 GGUF + mmproj-model-f16.gguf（视觉投影器，缺它看不了图）
#
# 三种部署方式与本系统 JEV_MODE 的对应关系：
#   1) chat     只跑本脚本即可，JEV_ENDPOINT=http://127.0.0.1:18498
#               （llama-server 的 /v1/chat/completions；模型无 LM head，只返回打分）
#               注意 18499 已分配给 MiniCPM-OCR 1.0 识别服务，两者端口必须错开
#   2) rm_score 【推荐】本脚本 + 官方 render+score 服务（另开一个终端）：
#               cd MiniCPM-OCR/scripts/minicpm-ocr-jev
#               JEV_BACKEND_CONFIG=sdk/backends/llamacpp.yaml \
#                 bash sdk/start_render_score.sh 18500 http://127.0.0.1:18499
#               JEV_ENDPOINT=http://127.0.0.1:18500, JEV_MODE=rm_score
#               支持 /v1/rm/score_best，可在双引擎冲突时让 Jev 自动选优
#   3) score    本脚本 + 官方 score-only 服务：
#               JEV_BACKEND_CONFIG=sdk/backends/llamacpp.yaml \
#                 bash sdk/start_score.sh 18501 http://127.0.0.1:18499
#               JEV_ENDPOINT=http://127.0.0.1:18501, JEV_MODE=score
#               （调用方需自己把候选文本渲染成图，中文字体影响绝对分值）
#
# 启动后：JEV_ENABLED=true，在「设置 → 本地模型引擎」里点「测试连接 / 保存」。
# 注意：Jev 是 2B 质检模型，只给 OCR 候选打 0~1 分，不负责识别文字。
# 手动下载权重时，把下面两个文件放进与本仓库同级的 models/jev/ 目录：
#   ../models/jev/
# 该目录位于 git 仓库之外，GB 级权重不会被提交。
# ---------------------------------------------------------------------------
set -euo pipefail

REPO="openbmb/MiniCPM-OCR-Jev-gguf"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE="$(cd "$SCRIPT_DIR/../.." && pwd)"
MODEL_DIR="${JEV_MODEL_DIR:-$WORKSPACE/models/jev}"
GGUF="${JEV_GGUF_FILE:-MiniCPM-OCR-Jev-Q4_K_M.gguf}"
MMPROJ="${JEV_MMPROJ_FILE:-mmproj-model-f16.gguf}"
PORT="${JEV_LLAMA_PORT:-18498}"
GPU_LAYERS="${JEV_GPU_LAYERS:-999}"
CTX="${JEV_CTX_SIZE:-32768}"

# --- Resolve llama-server (same auto-discovery as the OCR script) -----------
# Priority: explicit LLAMA_SERVER_BIN > PATH > prebuilt package in workspace.
# Jev REQUIRES llama.cpp >= b13044 (older builds report
# "unsupported decision model type: openbmb-minicpm-ocr-jev"). So the newest
# b13044 package is preferred; b11901 is kept only as a last-resort fallback
# for the OCR model, and will NOT work for Jev.
if [ -n "${LLAMA_SERVER_BIN:-}" ]; then
  LLAMA_BIN="$LLAMA_SERVER_BIN"
elif command -v llama-server >/dev/null 2>&1; then
  LLAMA_BIN="$(command -v llama-server)"
else
  LLAMA_BIN=""
  for candidate in "$WORKSPACE"/llama-b13044-bin-win-*/llama-server.exe \
                   "$WORKSPACE"/llama.cpp/build/bin/llama-server.exe \
                   "$WORKSPACE"/llama.cpp/build/bin/llama-server \
                   "$WORKSPACE"/llama-b11901-bin-win-*/llama-server.exe; do
    if [ -x "$candidate" ]; then LLAMA_BIN="$candidate"; break; fi
  done
fi
if [ -z "$LLAMA_BIN" ] || ! { [ -x "$LLAMA_BIN" ] || command -v "$LLAMA_BIN" >/dev/null 2>&1; }; then
  echo "[!] 未找到 llama-server。Jev 需要 llama.cpp >= b13044，请下载官方预编译包解压到工作区根目录：" >&2
  echo "    https://github.com/ggml-org/llama.cpp/releases/tag/b13044" >&2
  echo "    或用 LLAMA_SERVER_BIN=/path/to/llama-server 指定可执行文件。" >&2
  exit 1
fi
echo "[*] llama-server: $LLAMA_BIN"

mkdir -p "$MODEL_DIR"
for file in "$GGUF" "$MMPROJ"; do
  if [ ! -f "$MODEL_DIR/$file" ]; then
    echo "[*] 缺少权重 $file，开始下载 ..."
    if ! command -v hf >/dev/null 2>&1; then
      echo "[!] 需要 huggingface_hub CLI：python -m pip install -U 'huggingface_hub[cli]'" >&2
      echo "    或手动从 https://huggingface.co/$REPO 下载到 $MODEL_DIR" >&2
      exit 1
    fi
    HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}" \
      hf download "$REPO" --include "$file" --local-dir "$MODEL_DIR"
  fi
done

echo "[*] forward engine: $MODEL_DIR/$GGUF + $MMPROJ"
echo "[*] 监听 http://127.0.0.1:$PORT  (health: /health)"
echo "[*] 日志出现 'decision model type: openbmb-minicpm-ocr-jev' 即表示模型被正确识别"
exec "$LLAMA_BIN" \
  -m "$MODEL_DIR/$GGUF" \
  --mmproj "$MODEL_DIR/$MMPROJ" \
  -ngl "$GPU_LAYERS" \
  -c "$CTX" \
  --host 127.0.0.1 \
  --port "$PORT"
