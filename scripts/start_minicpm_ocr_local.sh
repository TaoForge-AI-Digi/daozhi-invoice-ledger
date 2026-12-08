#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 启动本地 MiniCPM-OCR 1.0 GGUF 识别引擎（1.3B 多模态，llama.cpp）
#
# 权重仓库：https://huggingface.co/openbmb/MiniCPM-OCR-1.0-gguf
# 必需两份文件：主模型 GGUF + mmproj-model-f16-4x.gguf（4× 视觉投影器，缺它看不了图）
# 默认 Q8_0（0.81 GB，近无损）；显存/磁盘紧张可改 OCR1_GGUF_FILE=MiniCPM-OCR-1_0-Q4_K_M.gguf
#
# 服务：http://127.0.0.1:18499 ，OpenAI 兼容 /v1/chat/completions，模型名 minicpm-ocr
# 启动后在「设置 → 本地模型引擎」把 MINICPM_OCR_ENABLED 打开并点「测试识别」。
#
# 端口约定（三个本地服务互不冲突）：
#   18499  MiniCPM-OCR 1.0 识别        <- 本脚本
#   18498  MiniCPM-OCR-Jev 判卷 chat   <- start_jev_local.sh
#   18500  Jev 官方 render+score
#   18501  Jev 官方 score-only
#
# 手动下载权重时，把下面两个文件放进与本仓库同级的 models/minicpm-ocr-1.0-gguf/ 目录：
#   ../models/minicpm-ocr-1.0-gguf/
# 脚本会自动跳过已存在的文件，不会重复下载。
# 该目录位于 git 仓库之外，GB 级权重不会被提交。
#
# 官方推荐的第三个文件（来自另一个仓库，0.30 GB，可选加速）：
#   dspark-MiniCPM-OCR-1_0-Q8_0.gguf
#   https://huggingface.co/openbmb/MiniCPM-OCR-1.0-DSpark-gguf
# 放进同一目录即可，脚本检测到会自动启用 DSpark 投机解码；
# 不放也能正常识别（标准自回归解码），只是慢一些。
# ---------------------------------------------------------------------------
set -euo pipefail

REPO="openbmb/MiniCPM-OCR-1.0-gguf"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE="$(cd "$SCRIPT_DIR/../.." && pwd)"
# Default lives in <workspace>/models (outside the git repo, same place as
# PP-DocLayoutV3_infer). Override with OCR1_MODEL_DIR if you keep weights elsewhere.
MODEL_DIR="${OCR1_MODEL_DIR:-$WORKSPACE/models/minicpm-ocr-1.0-gguf}"
GGUF="${OCR1_GGUF_FILE:-MiniCPM-OCR-1_0-Q8_0.gguf}"
MMPROJ="${OCR1_MMPROJ_FILE:-mmproj-model-f16-4x.gguf}"
DSPARK="${OCR1_DSPARK_FILE:-dspark-MiniCPM-OCR-1_0-Q8_0.gguf}"
PORT="${OCR1_PORT:-18499}"
CTX="${OCR1_CTX_SIZE:-8192}"
HF_BASE="${HF_ENDPOINT:-https://huggingface.co}"

# --- Resolve llama-server ---------------------------------------------------
# Priority: explicit LLAMA_SERVER_BIN > PATH > prebuilt package in workspace.
# b13044 is preferred so that the SAME llama.cpp build can serve both the OCR
# model and the Jev judge (Jev requires >= b13044). b11901 is kept as a
# last-resort fallback for OCR only.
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
  echo "[!] 未找到 llama-server。请下载官方 b13044 预编译包解压到工作区根目录：" >&2
  echo "    https://github.com/ggml-org/llama.cpp/releases/tag/b13044" >&2
  echo "    或用 LLAMA_SERVER_BIN=/path/to/llama-server 指定可执行文件。" >&2
  exit 1
fi
echo "[*] llama-server: $LLAMA_BIN"

# --- Auto-detect GPU offload ------------------------------------------------
# Override with OCR1_GPU_LAYERS=0 to force CPU, or =99 to force full offload.
GPU_LAYERS="${OCR1_GPU_LAYERS:-}"
if [ -z "$GPU_LAYERS" ]; then
  DEVICES="$("$LLAMA_BIN" --list-devices 2>/dev/null || true)"
  if printf '%s' "$DEVICES" | grep -qiE "vulkan|cuda|rocm|sycl"; then
    GPU_LAYERS=99
  else
    GPU_LAYERS=0
  fi
fi
echo "[*] GPU layers   : $GPU_LAYERS"

mkdir -p "$MODEL_DIR"
for file in "$GGUF" "$MMPROJ"; do
  if [ ! -f "$MODEL_DIR/$file" ]; then
    echo "[*] 下载权重 $file ..."
    curl -fL --retry 3 --retry-delay 2 \
      -o "$MODEL_DIR/$file" \
      "$HF_BASE/$REPO/resolve/main/$file" \
      || {
        echo "[!] Hugging Face 下载失败，可改用 ModelScope 镜像：" >&2
        echo "    https://modelscope.cn/models/OpenBMB/MiniCPM-OCR-1.0-gguf" >&2
        echo "    或设置 HF_ENDPOINT=https://hf-mirror.com 后重试。" >&2
        exit 1
      }
  fi
done

EXTRA=()
if [ "${OCR1_DSPARK:-1}" != "0" ] && [ -f "$MODEL_DIR/$DSPARK" ]; then
  # Official DSpark speculative decoding (llamacpp_deploy.md section 3)
  EXTRA+=(
    --model-draft "$MODEL_DIR/$DSPARK"
    --spec-type draft-dspark
    --spec-draft-n-max 15
  )
  if [ "$GPU_LAYERS" != "0" ]; then
    EXTRA+=(--gpu-layers-draft 99)
  fi
  echo "[*] DSpark  : 投机解码已启用 ($DSPARK)"
else
  echo "[*] DSpark  : 未找到 $DSPARK，使用标准解码（可手动下载以加速）"
fi
if [ "$GPU_LAYERS" = "0" ]; then
  # CPU-only 时必须关闭 mmproj offload（官方 llamacpp_deploy.md 说明）
  EXTRA+=(--no-mmproj-offload)
fi

echo "[*] model   : $MODEL_DIR/$GGUF"
echo "[*] mmproj  : $MODEL_DIR/$MMPROJ"
echo "[*] endpoint: http://127.0.0.1:$PORT/v1/chat/completions  (alias=minicpm-ocr)"
exec "$LLAMA_BIN" \
  -m "$MODEL_DIR/$GGUF" \
  --mmproj "$MODEL_DIR/$MMPROJ" \
  -ngl "$GPU_LAYERS" \
  -c "$CTX" \
  --parallel 1 \
  --host 127.0.0.1 \
  --port "$PORT" \
  --alias minicpm-ocr \
  --jinja \
  --reasoning off \
  "${EXTRA[@]}"
