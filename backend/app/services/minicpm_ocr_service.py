"""Local MiniCPM-OCR 1.0 (GGUF / llama.cpp) document-recognition client.

Weights: https://huggingface.co/openbmb/MiniCPM-OCR-1.0-gguf

Unlike ``MiniCPM-OCR-Jev-gguf`` (a 2B *scoring* model with no LM head), this is
the 1.3B multimodal *recognition* model. It is served by llama-server and
exposes an OpenAI-compatible ``/v1/chat/completions`` endpoint::

    llama-server --model MiniCPM-OCR-1_0-Q8_0.gguf \
                 --mmproj mmproj-model-f16-4x.gguf \
                 --port 18499 --alias minicpm-ocr --jinja --reasoning off

Two backends are supported:

* ``direct`` (default) -- POST the whole page image to the vision endpoint.
  Zero extra Python dependencies, fully offline, works on Python 3.13.
* ``sdk`` -- official two-stage pipeline (PP-DocLayoutV3 layout detection +
  per-region recognition + Markdown assembly). PaddlePaddle 3.x / PaddleX /
  ``minicpm-ocr[all]`` live in an isolated Python 3.12 venv (``.venv-ocr``);
  this service invokes ``scripts/minicpm_ocr_sdk_parse.py`` via subprocess so
  the main backend stays on its lean 3.13 environment.

Two output modes (``direct`` backend):

* ``fields`` -- prompt for a strict JSON object whose keys match
  ``invoice_core.reconcile.COMPARABLE_FIELDS``; normalized here.
* ``text``   -- literal transcription, handed to ``FieldExtractor``.

Every failure returns ``MiniCpmOcrResult(ok=False)`` instead of raising, so
the caller can fall back to PaddleOCR / the PDF text layer.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

MINICPM_OCR_MODEL_REPO = "openbmb/MiniCPM-OCR-1.0-gguf"
MINICPM_OCR_MODEL_CARD = f"https://huggingface.co/{MINICPM_OCR_MODEL_REPO}"
MINICPM_OCR_DEFAULT_GGUF = "MiniCPM-OCR-1_0-Q8_0.gguf"
MINICPM_OCR_DEFAULT_MMPROJ = "mmproj-model-f16-4x.gguf"

# ocr_service.py lives at <repo>/backend/app/services/
_REPO_ROOT = Path(__file__).resolve().parents[3]
_WORKSPACE_ROOT = _REPO_ROOT.parent
_SDK_PARSE_SCRIPT = _REPO_ROOT / "scripts" / "minicpm_ocr_sdk_parse.py"

# Keep in sync with invoice_core.reconcile.COMPARABLE_FIELDS
FIELD_KEYS = (
    "invoice_number",
    "issue_date",
    "buyer_name",
    "buyer_tax_id",
    "seller_name",
    "seller_tax_id",
    "item_name",
    "total_with_tax",
    "amount",
    "tax_amount",
    "tax_rate",
)
NUMERIC_KEYS = frozenset({"total_with_tax", "amount", "tax_amount"})

# Small local models occasionally answer with Chinese labels instead of keys.
FIELD_ALIASES: dict[str, str] = {
    "invoice_number": "invoice_number", "发票号码": "invoice_number", "发票号": "invoice_number",
    "票据号码": "invoice_number", "票号": "invoice_number", "number": "invoice_number",
    "issue_date": "issue_date", "开票日期": "issue_date", "日期": "issue_date", "date": "issue_date",
    "buyer_name": "buyer_name", "购买方名称": "buyer_name", "购方名称": "buyer_name",
    "买方名称": "buyer_name", "购买方": "buyer_name", "buyer": "buyer_name",
    "buyer_tax_id": "buyer_tax_id", "购买方纳税人识别号": "buyer_tax_id",
    "购方税号": "buyer_tax_id", "买方税号": "buyer_tax_id",
    "seller_name": "seller_name", "销售方名称": "seller_name", "销方名称": "seller_name",
    "卖方名称": "seller_name", "销售方": "seller_name", "seller": "seller_name",
    "seller_tax_id": "seller_tax_id", "销售方纳税人识别号": "seller_tax_id",
    "销方税号": "seller_tax_id", "卖方税号": "seller_tax_id",
    "item_name": "item_name", "项目名称": "item_name", "货物或应税劳务名称": "item_name",
    "货物名称": "item_name", "商品名称": "item_name", "item": "item_name",
    "total_with_tax": "total_with_tax", "价税合计": "total_with_tax",
    "含税金额": "total_with_tax", "合计金额": "total_with_tax", "total": "total_with_tax",
    "amount": "amount", "不含税金额": "amount", "金额": "amount", "subtotal": "amount",
    "tax_amount": "tax_amount", "税额": "tax_amount", "tax": "tax_amount",
    "tax_rate": "tax_rate", "税率": "tax_rate", "征收率": "tax_rate", "rate": "tax_rate",
}

FIELDS_PROMPT = """你是一个中国增值税发票与票据的结构化识别器。仔细读取图片中的全部文字，按票面原样提取字段。

只输出一个 JSON 对象，不要 Markdown 代码块、不要解释、不要输出 JSON 之外的任何文字。键名必须严格使用下列英文 key，票面上找不到或看不清的填 null：
{
  "invoice_number": "发票号码或票据号码（原样字符串）",
  "issue_date": "开票日期，格式 YYYY-MM-DD",
  "buyer_name": "购买方名称",
  "buyer_tax_id": "购买方纳税人识别号",
  "seller_name": "销售方名称",
  "seller_tax_id": "销售方纳税人识别号",
  "item_name": "货物或应税劳务名称、项目名称",
  "total_with_tax": "价税合计小写金额（纯数字字符串）",
  "amount": "不含税金额（纯数字字符串）",
  "tax_amount": "税额（纯数字字符串）",
  "tax_rate": "税率，如 13% 或 免税"
}

规则：
1. 金额只保留数字与小数点，去掉 ¥ ￥ , 空格、货币符号和单位。
2. 日期统一 YYYY-MM-DD，例如 2026年11月3日 转成 2026-11-03。
3. 严禁猜测或编造票面没有的信息；宁可填 null。
4. 若图片不是票据，输出全部字段为 null 的对象。"""

TEXT_PROMPT = """请逐行转录这张票据图片中的全部文字，保持票面原有的阅读顺序，表格可以按行展开。只输出转录文本本身，不要解释、不要总结、不要添加原文没有的内容。"""


@dataclass(frozen=True)
class MiniCpmOcrResult:
    """Normalized outcome of one local recognition call."""

    ok: bool
    raw_text: str = ""
    fields: dict[str, Any] = field(default_factory=dict)
    verdict: str = "error"  # parsed | disabled | unavailable | error | empty | unparseable
    detail: str = ""
    elapsed_ms: int = 0

    @property
    def usable(self) -> bool:
        return self.ok and bool(self.raw_text.strip() or self.fields)


def _b64_data_uri(data: bytes, mime_type: str = "image/png") -> str:
    return f"data:{mime_type};base64,{base64.b64encode(data).decode('ascii')}"


def _clean_numeric(value: Any) -> Optional[str]:
    """Strip currency symbols / separators, keep a plain decimal string."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        value = str(value)
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "n/a", "-", "无"):
        return None
    text = re.sub(r"[¥￥$€,，\s元]", "", text)
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    return match.group(0) if match else None


def _clean_date(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "n/a", "-", "无"):
        return None
    match = re.search(r"(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})", text)
    if match:
        return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    match = re.search(r"(\d{4})(\d{2})(\d{2})", text)
    return f"{match.group(1)}-{match.group(2)}-{match.group(3)}" if match else None


def _clean_text_value(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    text = str(value).strip()
    if not text or text.lower() in ("null", "none", "n/a", "-", "无", "未知"):
        return None
    return text[:500]


def _find_json_object(text: str) -> Optional[dict[str, Any]]:
    """Extract the first JSON object from a possibly fenced / chatty response."""
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE)
    candidate = fenced.group(1) if fenced else None
    if candidate is None:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start >= 0 and end > start:
            candidate = cleaned[start : end + 1]
    if not candidate:
        return None
    try:
        parsed = json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        try:
            parsed = json.loads(re.sub(r",\s*([}\]])", r"\1", candidate))
        except (json.JSONDecodeError, TypeError):
            return None
    return parsed if isinstance(parsed, dict) else None


def normalize_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """Map arbitrary model JSON keys onto the canonical invoice field schema."""
    result: dict[str, Any] = {}
    for raw_key, raw_value in payload.items():
        key = FIELD_ALIASES.get(str(raw_key).strip().lower()) or FIELD_ALIASES.get(
            str(raw_key).strip()
        )
        if key is None or key in result:
            continue
        if key in NUMERIC_KEYS:
            result[key] = _clean_numeric(raw_value)
        elif key == "issue_date":
            result[key] = _clean_date(raw_value)
        else:
            result[key] = _clean_text_value(raw_value)
    return result


def extract_chat_text(payload: dict[str, Any]) -> str:
    """Read ``choices[0].message.content`` from an OpenAI-compatible reply."""
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") or first.get("delta") or {}
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        return "".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") in (None, "text")
        ).strip()
    if isinstance(content, str):
        return content.strip()
    return first.get("text", "").strip() if isinstance(first.get("text"), str) else ""


def resolve_sdk_python(configured: str = "") -> Optional[str]:
    """Locate the isolated Python 3.12 environment with Paddle 3.x / SDK."""
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.exists():
            return str(candidate)
    for relative in (".venv-ocr/Scripts/python.exe", ".venv-ocr/bin/python"):
        candidate = _WORKSPACE_ROOT / relative
        if candidate.exists():
            return str(candidate)
    return None


def sdk_environment() -> dict[str, Any]:
    """Report whether the optional official-SDK environment is ready."""
    python = resolve_sdk_python(get_settings().minicpm_ocr_sdk_python)
    return {
        "python": python,
        "script": str(_SDK_PARSE_SCRIPT) if _SDK_PARSE_SCRIPT.exists() else None,
        "ready": bool(python and _SDK_PARSE_SCRIPT.exists()),
    }


class MiniCpmOcrService:
    """Client for a locally deployed MiniCPM-OCR 1.0 GGUF service."""

    def __init__(self):
        self._lock = threading.Lock()

    @property
    def settings(self):
        return get_settings()

    def config(self) -> dict[str, Any]:
        cfg = self.settings
        sdk = sdk_environment()
        return {
            "enabled": bool(cfg.minicpm_ocr_enabled),
            "backend": cfg.minicpm_ocr_backend,
            "endpoint": cfg.minicpm_ocr_endpoint,
            "model": cfg.minicpm_ocr_model,
            "output_mode": cfg.minicpm_ocr_output_mode,
            "timeout": float(cfg.minicpm_ocr_timeout),
            "max_tokens": int(cfg.minicpm_ocr_max_tokens),
            "dpi": int(cfg.minicpm_ocr_dpi),
            "max_pages": int(cfg.minicpm_ocr_max_pages),
            "fallback_paddle": bool(cfg.minicpm_ocr_fallback_paddle),
            "gguf_file": cfg.minicpm_ocr_gguf_file or MINICPM_OCR_DEFAULT_GGUF,
            "mmproj_file": cfg.minicpm_ocr_mmproj_file or MINICPM_OCR_DEFAULT_MMPROJ,
            "sdk_python": cfg.minicpm_ocr_sdk_python,
            "sdk_device": cfg.minicpm_ocr_sdk_device,
            "sdk_timeout": float(cfg.minicpm_ocr_sdk_timeout),
            "sdk_ready": sdk["ready"],
            "sdk_python_path": sdk["python"],
            "model_repo": MINICPM_OCR_MODEL_REPO,
            "model_card": MINICPM_OCR_MODEL_CARD,
        }

    def is_enabled(self) -> bool:
        return bool(self.settings.minicpm_ocr_enabled)

    def _base_url(self) -> str:
        return (self.settings.minicpm_ocr_endpoint or "").strip().rstrip("/")

    def health(self, force: bool = False) -> dict[str, Any]:
        """Probe the local service. Never raises; used by the settings UI."""
        cfg = self.config()
        base = self._base_url()
        if not cfg["enabled"] and not force:
            return {
                "reachable": False,
                "status": "disabled",
                "detail": "本地 MiniCPM-OCR 1.0 未启用（MINICPM_OCR_ENABLED=true 开启）",
                **cfg,
            }
        if cfg["backend"] == "sdk":
            return {
                "reachable": False,
                "status": "sdk",
                "detail": (
                    "SDK 两阶段通道就绪（Paddle 3.x + PP-DocLayoutV3）"
                    if cfg["sdk_ready"]
                    else "SDK 环境未就绪：请先运行 scripts/setup_minicpm_ocr_sdk.sh"
                ),
                **cfg,
            }
        if not base:
            return {
                "reachable": False,
                "status": "unconfigured",
                "detail": "MINICPM_OCR_ENDPOINT 为空",
                **cfg,
            }
        for path in ("/health", "/v1/models"):
            try:
                with httpx.Client(timeout=3.0) as client:
                    response = client.get(f"{base}{path}")
                if response.status_code < 400:
                    return {
                        "reachable": True,
                        "status": "ok",
                        "detail": f"llama-server {path} 正常（{cfg['model']}）",
                        **cfg,
                    }
            except Exception:  # noqa: BLE001 - health probe must be non-fatal
                continue
        return {
            "reachable": False,
            "status": "offline",
            "detail": f"无法连接 {base}，请先运行 scripts/start_minicpm_ocr_local.sh",
            **cfg,
        }

    def parse(
        self,
        image_bytes: bytes,
        mime_type: str = "image/png",
        force: bool = False,
    ) -> MiniCpmOcrResult:
        """Recognize one page via the llama-server vision endpoint (direct)."""
        cfg = self.config()
        if not cfg["enabled"] and not force:
            return MiniCpmOcrResult(False, verdict="disabled", detail="本地 MiniCPM-OCR 1.0 未启用")
        if not image_bytes:
            return MiniCpmOcrResult(False, verdict="empty", detail="缺少图片数据")
        base = self._base_url()
        if not base:
            return MiniCpmOcrResult(False, verdict="unconfigured", detail="MINICPM_OCR_ENDPOINT 为空")

        mode = cfg["output_mode"]
        prompt = TEXT_PROMPT if mode == "text" else FIELDS_PROMPT
        payload: dict[str, Any] = {
            "model": cfg["model"],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": _b64_data_uri(image_bytes, mime_type)},
                        },
                    ],
                }
            ],
            "stream": False,
            "temperature": 0,
            "max_tokens": cfg["max_tokens"],
            # vLLM deployments need this; llama.cpp ignores unknown fields.
            "chat_template_kwargs": {"enable_thinking": False},
        }

        start = time.monotonic()
        try:
            with httpx.Client(timeout=float(cfg["timeout"])) as client:
                response = client.post(f"{base}/v1/chat/completions", json=payload)
            if response.status_code >= 400:
                raise RuntimeError(
                    f"本地 OCR 服务返回 HTTP {response.status_code}: {response.text[:200]}"
                )
            data = response.json()
            if not isinstance(data, dict):
                raise RuntimeError("本地 OCR 服务返回的 JSON 不是对象")
        except Exception as exc:  # noqa: BLE001 - must fall back, never break parsing
            logger.warning("MiniCPM-OCR 1.0 request failed: %s", exc)
            return MiniCpmOcrResult(
                False,
                verdict="unavailable",
                detail=str(exc)[:200],
                elapsed_ms=int((time.monotonic() - start) * 1000),
            )

        elapsed_ms = int((time.monotonic() - start) * 1000)
        content = extract_chat_text(data)
        if not content:
            return MiniCpmOcrResult(
                False, verdict="empty", detail="模型返回空内容", elapsed_ms=elapsed_ms
            )
        if mode == "text":
            return MiniCpmOcrResult(True, raw_text=content, verdict="parsed", elapsed_ms=elapsed_ms)

        parsed = _find_json_object(content)
        if parsed is None:
            # A non-JSON reply is still useful text; let FieldExtractor handle it.
            return MiniCpmOcrResult(
                True,
                raw_text=content,
                verdict="parsed",
                detail="模型未返回 JSON，已降级为文本交给字段抽取器",
                elapsed_ms=elapsed_ms,
            )
        fields = normalize_fields(parsed)
        if not any(value for value in fields.values()):
            return MiniCpmOcrResult(
                False,
                raw_text=content,
                verdict="empty",
                detail="模型返回的 JSON 中没有可用字段",
                elapsed_ms=elapsed_ms,
            )
        # Deterministic text form: audit trail + input for the local Jev scorer.
        raw_text = "\n".join(f"{key}: {value}" for key, value in fields.items() if value)
        return MiniCpmOcrResult(
            True, raw_text=raw_text, fields=fields, verdict="parsed", elapsed_ms=elapsed_ms
        )

    def parse_sdk(
        self,
        file_data: bytes,
        file_type: str,
        force: bool = False,
    ) -> MiniCpmOcrResult:
        """Run the official two-stage pipeline in the isolated SDK venv.

        ``scripts/minicpm_ocr_sdk_parse.py`` is executed with the Python 3.12
        interpreter that owns PaddlePaddle 3.x / PaddleX / minicpm-ocr[all].
        It returns document-level Markdown, which the caller feeds through
        ``FieldExtractor`` (same path as PaddleOCR text output).
        """
        cfg = self.config()
        if not cfg["enabled"] and not force:
            return MiniCpmOcrResult(False, verdict="disabled", detail="本地 MiniCPM-OCR 1.0 未启用")
        if not cfg["sdk_ready"]:
            return MiniCpmOcrResult(
                False,
                verdict="unavailable",
                detail="SDK 环境未就绪：缺少 .venv-ocr 或 scripts/minicpm_ocr_sdk_parse.py",
            )
        if not file_data:
            return MiniCpmOcrResult(False, verdict="empty", detail="缺少文件数据")

        suffix = ".pdf" if file_type == "pdf" else ".png"
        start = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(prefix="minicpm-ocr-sdk-") as tmp:
                tmp_dir = Path(tmp)
                input_path = tmp_dir / f"input{suffix}"
                input_path.write_bytes(file_data)
                output_dir = tmp_dir / "output"
                layout_dir = _WORKSPACE_ROOT / "models" / "PP-DocLayoutV3_infer"
                request = {
                    "input": str(input_path),
                    "output_dir": str(output_dir),
                    "run_root": str(tmp_dir / "run"),
                    "layout_dir": str(layout_dir),
                    "server_url": self._base_url() or "http://127.0.0.1:18499",
                    "model": cfg["model"],
                    "device": cfg["sdk_device"],
                    "max_model_len": 8192,
                }
                proc = subprocess.run(
                    [str(cfg["sdk_python_path"]), str(_SDK_PARSE_SCRIPT)],
                    input=json.dumps(request),
                    text=True,
                    capture_output=True,
                    timeout=float(cfg["sdk_timeout"]),
                    encoding="utf-8",
                    errors="replace",
                )
                stdout_lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
                if not stdout_lines:
                    raise RuntimeError(
                        f"SDK 无输出（exit={proc.returncode}）：{(proc.stderr or '')[:200]}"
                    )
                data = json.loads(stdout_lines[-1])
                if not data.get("ok"):
                    raise RuntimeError(str(data.get("detail") or "SDK 解析失败")[:200])
                markdown = str(data.get("markdown") or "").strip()
                if not markdown:
                    return MiniCpmOcrResult(
                        False,
                        verdict="empty",
                        detail="SDK 未产出 Markdown",
                        elapsed_ms=int((time.monotonic() - start) * 1000),
                    )
                return MiniCpmOcrResult(
                    True,
                    raw_text=markdown,
                    verdict="parsed",
                    detail="官方 SDK 两阶段（PP-DocLayoutV3 + 区域识别）",
                    elapsed_ms=int((time.monotonic() - start) * 1000),
                )
        except Exception as exc:  # noqa: BLE001 - fall back to PaddleOCR
            logger.warning("MiniCPM-OCR SDK pipeline failed: %s", exc)
            return MiniCpmOcrResult(
                False,
                verdict="unavailable",
                detail=str(exc)[:200],
                elapsed_ms=int((time.monotonic() - start) * 1000),
            )


_minicpm_ocr_service: Optional[MiniCpmOcrService] = None
_minicpm_ocr_lock = threading.Lock()


def get_minicpm_ocr_service() -> MiniCpmOcrService:
    """Thread-safe singleton for the local OCR 1.0 client."""
    global _minicpm_ocr_service
    if _minicpm_ocr_service is None:
        with _minicpm_ocr_lock:
            if _minicpm_ocr_service is None:
                _minicpm_ocr_service = MiniCpmOcrService()
    return _minicpm_ocr_service


__all__ = [
    "FIELD_KEYS",
    "MiniCpmOcrResult",
    "MiniCpmOcrService",
    "extract_chat_text",
    "get_minicpm_ocr_service",
    "normalize_fields",
    "resolve_sdk_python",
    "sdk_environment",
]
