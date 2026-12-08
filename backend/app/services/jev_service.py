"""Local MiniCPM-OCR-Jev (GGUF / llama.cpp) quality-scoring client.

Weights: https://huggingface.co/openbmb/MiniCPM-OCR-Jev-gguf

Jev is a 2B *decision* model, not an OCR/text-generation model. Given an image
region plus an OCR candidate it returns a 0..1 consistency score. In llama.cpp
it has no LM head, so text-generation endpoints are unavailable; the official
score service wraps the forward engine. Three deployment shapes are supported:

===================  ==================================  =========================
JEV_MODE             Service                              Endpoint
===================  ==================================  =========================
``systemone`` (def.) llama-server >= b13044, decision     POST /v1/systemone
                     model native endpoint
``rm_score``         render+score SDK :18500             POST /v1/rm/score
                     (also /v1/rm/score_best)              POST /v1/rm/score_best
``score``            score-only SDK :18501                POST /v1/score
``chat``             legacy llama-server chat route        POST /v1/chat/completions
===================  ==================================  =========================

``/v1/systemone`` contract (verified against llama.cpp b13044):

    {
      "state": "<OCR text>",
      "images": ["data:image/png;base64,<original>",
                 "data:image/png;base64,<rendered text>"],
      "questions": {"q1": {"type": "choice",
                           "criteria": {"0": null, "1": null}}}
    }

It answers with ``answers.q1.probabilities`` where index ``1`` is "the rendered
transcription matches the original".  ``score`` therefore returns P(choice=1).

IMPORTANT calibration note: the absolute value is heavily influenced by how
faithfully the candidate text is rendered to an image, so it is treated as a
*relative* arbitration signal (see ``score_best``).  An absolute floor is only
enforced when the operator explicitly sets ``JEV_THRESHOLD``.

Only ``verdict == "scored"`` (or an explicit numeric score with no error) is
treated as a real score. Failure is returned as ``JevResult(verdict="error")``
and never silently interpreted as "low quality", so the caller can fall back
to the original reconcile decision instead of corrupting data.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import logging
import re
import threading
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Optional

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

JEV_MODEL_REPO = "openbmb/MiniCPM-OCR-Jev-gguf"
JEV_MODEL_CARD = f"https://huggingface.co/{JEV_MODEL_REPO}"
JEV_DEFAULT_GGUF = "MiniCPM-OCR-Jev-Q4_K_M.gguf"
JEV_DEFAULT_MMPROJ = "mmproj-model-f16.gguf"

SCORE_KEYS = ("prob_yes", "prob_1", "score", "probability", "quality_score")

# Font candidates for rendering candidate text in ``score`` mode (CJK first).
_FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


@dataclass(frozen=True)
class JevResult:
    """Normalized outcome of one Jev scoring call."""

    score: Optional[float]
    verdict: str  # scored | error | unavailable | disabled | empty
    mode: str
    detail: str = ""

    @property
    def usable(self) -> bool:
        return self.verdict == "scored" and self.score is not None


def _b64(data: bytes) -> str:
    """Base64 body WITHOUT the ``data:image/png;base64,`` prefix (Jev API rule)."""
    return base64.b64encode(data).decode("ascii")


def _data_url(data: bytes) -> str:
    """Base64 data URL (required by /v1/systemone media fields)."""
    return "data:image/png;base64," + _b64(data)


def normalize_image(image_bytes: bytes, max_side: int = 1600) -> bytes:
    """Downscale/re-encode an image to a JPEG-safe PNG llama.cpp can chunk.

    llama-server b13044 returns ``failed to process mtmd chunk`` for very large
    PNGs (e.g. a 2080x1200 scan re-encoded as PNG). Normalising to <= 1600px
    and RGB PNG removes that failure mode without hurting OCR legibility.
    """
    try:
        from PIL import Image

        with Image.open(BytesIO(image_bytes)) as image:
            rgb = image.convert("RGB")
            if max(rgb.size) > max_side:
                rgb.thumbnail((max_side, max_side))
            buffer = BytesIO()
            rgb.save(buffer, format="PNG")
            return buffer.getvalue()
    except Exception:  # noqa: BLE001 - fall back to the original bytes
        return image_bytes


def _as_score(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if score != score or score in (float("inf"), float("-inf")):
        return None
    return max(0.0, min(1.0, score))


def _extract_from_mapping(item: dict[str, Any]) -> tuple[Optional[float], str, str]:
    score = None
    for key in SCORE_KEYS:
        if key in item:
            score = _as_score(item.get(key))
            if score is not None:
                break
    error = item.get("error")
    verdict = str(item.get("verdict") or "").strip().lower()
    if error:
        return score, "error", str(error)[:200]
    if score is None:
        return None, "error", "响应中未找到概率分数"
    if verdict and verdict != "scored":
        return score, verdict, "Jev 未完成打分（verdict != scored）"
    return score, "scored", ""


def extract_score(payload: Any) -> JevResult:
    """Tolerantly parse a score/verdict from any supported Jev response shape."""
    if not isinstance(payload, dict):
        return JevResult(None, "error", "", "响应不是 JSON 对象")

    results = payload.get("results")
    if isinstance(results, list) and results and isinstance(results[0], dict):
        score, verdict, detail = _extract_from_mapping(results[0])
        return JevResult(score, verdict, "", detail)

    # Direct score object (score-only service variants, custom wrappers)
    if any(key in payload for key in SCORE_KEYS):
        score, verdict, detail = _extract_from_mapping(payload)
        return JevResult(score, verdict, "", detail)

    # llama-server / ModelBest chat-completions shape
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        message = (choices[0] or {}).get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        if isinstance(content, str):
            text = content.strip()
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    score, verdict, detail = _extract_from_mapping(parsed)
                    if score is not None:
                        return JevResult(score, verdict, "chat", detail)
            except (json.JSONDecodeError, TypeError):
                pass
            match = re.search(r"(?<![\d.])0?\.\d+|(?<![\d.])[01](?:\.0+)?(?![\d.])", text)
            if match:
                score = _as_score(match.group(0))
                verdict = str(payload.get("verdict") or "scored").strip().lower()
                return JevResult(score, verdict, "chat", text[:200])

    if payload.get("verdict"):
        return JevResult(None, str(payload["verdict"]).lower(), "", "响应只有 verdict，无分数")
    return JevResult(None, "error", "", "无法解析 Jev 响应")


def extract_systemone_score(payload: Any) -> JevResult:
    """Parse a ``/v1/systemone`` response into a consistency score (P(choice=1))."""
    if not isinstance(payload, dict):
        return JevResult(None, "error", "systemone", "响应不是 JSON 对象")
    if payload.get("error"):
        err = payload["error"]
        detail = err.get("message") if isinstance(err, dict) else str(err)
        return JevResult(None, "error", "systemone", str(detail)[:200])
    answers = payload.get("answers")
    if not isinstance(answers, dict) or not answers:
        return JevResult(None, "error", "systemone", "响应缺少 answers")
    first = next(iter(answers.values()))
    if not isinstance(first, dict):
        return JevResult(None, "error", "systemone", "answers 结构异常")
    probabilities = first.get("probabilities")
    if isinstance(probabilities, dict):
        score = _as_score(probabilities.get("1"))
        if score is not None:
            return JevResult(score, "scored", "systemone", "")
    choice = first.get("choice")
    if choice is not None:
        return JevResult(
            1.0 if str(choice) == "1" else 0.0,
            "scored",
            "systemone",
            "无概率，按 choice 归一",
        )
    return JevResult(None, "error", "systemone", "响应无 choice/probabilities")


def render_candidate_image(text: str, width: int = 900) -> bytes:
    """Render candidate OCR text into a PNG for the score-only /v1/score API.

    Best-effort: falls back to PIL's bitmap font when no CJK font is installed.
    The render environment affects absolute Jev scores, so this path is only a
    fallback; prefer ``rm_score`` (official renderer) for comparable numbers.
    """
    from PIL import Image, ImageDraw, ImageFont

    lines = (text or " ").splitlines() or [" "]
    lines = lines[:40]
    font_size = 22
    font = None
    for path in _FONT_CANDIDATES:
        try:
            font = ImageFont.truetype(path, font_size)
            break
        except (OSError, ValueError):
            continue
    if font is None:
        font = ImageFont.load_default()

    line_height = font_size + 10
    height = max(80, line_height * len(lines) + 32)
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        draw.text((16, 16 + index * line_height), line[:120], fill="black", font=font)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def paddleocr_installed() -> bool:
    """Return True when the optional PaddleOCR local engine is importable."""
    try:
        return importlib.util.find_spec("paddleocr") is not None
    except (ImportError, ValueError):
        return False


class JevService:
    """HTTP client for a locally deployed MiniCPM-OCR-Jev GGUF service."""

    def __init__(self):
        self._lock = threading.Lock()

    @property
    def settings(self):
        return get_settings()

    def config(self) -> dict[str, Any]:
        cfg = self.settings
        return {
            "enabled": bool(cfg.jev_enabled),
            "mode": cfg.jev_mode,
            "endpoint": cfg.jev_endpoint,
            "model": cfg.jev_model,
            "threshold": float(cfg.jev_threshold),
            "timeout": float(cfg.jev_timeout),
            "gguf_file": cfg.jev_gguf_file or JEV_DEFAULT_GGUF,
            "mmproj_file": cfg.jev_mmproj_file or JEV_DEFAULT_MMPROJ,
            "model_repo": JEV_MODEL_REPO,
            "model_card": JEV_MODEL_CARD,
        }

    def is_enabled(self) -> bool:
        return bool(self.settings.jev_enabled)

    def absolute_gate_enabled(self) -> bool:
        """Whether a low absolute score should force human review.

        ``systemone`` scores are only *relative* (they depend on how faithfully
        the candidate text was rendered), so an absolute floor is meaningless
        and disabled there; conflict arbitration still uses it.
        """
        cfg = self.config()
        return cfg["mode"] != "systemone" and float(cfg["threshold"]) > 0.0

    def _base_url(self) -> str:
        return (self.settings.jev_endpoint or "").strip().rstrip("/")

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        base = self._base_url()
        if not base:
            raise RuntimeError("JEV_ENDPOINT 未配置")
        url = f"{base}{path}"
        with httpx.Client(timeout=float(self.settings.jev_timeout)) as client:
            response = client.post(url, json=payload)
        if response.status_code >= 400:
            raise RuntimeError(f"Jev 服务返回 HTTP {response.status_code}: {response.text[:200]}")
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(f"Jev 服务返回非 JSON 响应: {response.text[:120]}") from exc
        if not isinstance(data, dict):
            raise RuntimeError("Jev 服务返回的 JSON 不是对象")
        return data

    def health(self, force: bool = False) -> dict[str, Any]:
        """Probe the local service. Never raises; used by the settings UI."""
        cfg = self.config()
        base = self._base_url()
        if not cfg["enabled"] and not force:
            return {
                "reachable": False,
                "status": "disabled",
                "detail": "本地 Jev 未启用（JEV_ENABLED=true 开启）",
                **cfg,
            }
        if not base:
            return {"reachable": False, "status": "unconfigured", "detail": "JEV_ENDPOINT 为空", **cfg}

        primary = "/health" if cfg["mode"] in ("chat", "systemone") else "/healthz"
        for path in (primary, "/health", "/healthz"):
            try:
                with httpx.Client(timeout=3.0) as client:
                    response = client.get(f"{base}{path}")
                if response.status_code < 400:
                    return {
                        "reachable": True,
                        "status": "ok",
                        "detail": f"{path} 正常",
                        **cfg,
                    }
            except Exception:  # noqa: BLE001 - health probe must be non-fatal
                continue
        return {
            "reachable": False,
            "status": "offline",
            "detail": f"无法连接 {base}，请先启动本地 Jev 服务",
            **cfg,
        }

    def score(
        self,
        image_bytes: bytes,
        ocr_text: str,
        category: str = "text",
        force: bool = False,
    ) -> JevResult:
        """Score one OCR candidate against the original image (0..1)."""
        cfg = self.config()
        mode = cfg["mode"]
        if not cfg["enabled"] and not force:
            return JevResult(None, "disabled", mode, "本地 Jev 未启用")
        if not image_bytes or not (ocr_text or "").strip():
            return JevResult(None, "empty", mode, "缺少图片或 OCR 文本")
        if category not in ("text", "formula", "table"):
            category = "text"

        image_b64 = _b64(image_bytes)
        try:
            if mode == "systemone":
                payload = {
                    "state": ocr_text,
                    "images": [
                        _data_url(normalize_image(image_bytes)),
                        _data_url(render_candidate_image(ocr_text)),
                    ],
                    "questions": {
                        "q1": {"type": "choice", "criteria": {"0": None, "1": None}}
                    },
                }
                try:
                    data = self._post("/v1/systemone", payload)
                except Exception:  # noqa: BLE001 - one retry for flaky mtmd chunking
                    data = self._post("/v1/systemone", payload)
                return extract_systemone_score(data)
            if mode == "rm_score":
                payload = {
                    "input_form": "ternary",
                    "items": [
                        {
                            "case_id": "invoice-0",
                            "image": image_b64,
                            "ocr_text": ocr_text,
                            "category": category,
                        }
                    ],
                }
                data = self._post("/v1/rm/score", payload)
            elif mode == "score":
                payload = {
                    "items": [
                        {
                            "original_image": image_b64,
                            "render_image": _b64(render_candidate_image(ocr_text)),
                            "ocr_text": ocr_text,
                        }
                    ]
                }
                data = self._post("/v1/score", payload)
            else:  # chat / llama-server
                payload = {
                    "model": cfg["model"],
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": ocr_text},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                                },
                            ],
                        }
                    ],
                    "stream": False,
                    "temperature": 0,
                    "max_tokens": 32,
                }
                data = self._post("/v1/chat/completions", payload)
        except Exception as exc:  # noqa: BLE001 - scoring failure must not break parsing
            logger.warning("Jev scoring failed (%s): %s", mode, exc)
            return JevResult(None, "unavailable", mode, str(exc)[:200])

        result = extract_score(data)
        return JevResult(result.score, result.verdict, mode, result.detail)

    def score_best(
        self,
        image_bytes: bytes,
        candidates: list[str],
        category: str = "text",
    ) -> tuple[int, list[JevResult]]:
        """Pick the best of several OCR candidates. Returns (-1, results) on failure."""
        cfg = self.config()
        valid = [str(c) for c in candidates if c is not None and str(c).strip()]
        if len(valid) < 2:
            return -1, []

        if cfg["mode"] == "rm_score" and cfg["enabled"]:
            try:
                payload = {
                    "input_form": "ternary",
                    "case_id": "field-conflict",
                    "image": _b64(image_bytes),
                    "category": category,
                    "candidates": valid,
                }
                data = self._post("/v1/rm/score_best", payload)
                scores = [_as_score(s) for s in data.get("scores", [])]
                verdicts = [str(v).lower() for v in data.get("verdicts", [])]
                if scores and all(s is not None for s in scores):
                    ok = all(v == "scored" for v in verdicts) if verdicts else True
                    if ok:
                        best = int(data.get("best_index", -1))
                        if not (0 <= best < len(scores)):
                            best = max(range(len(scores)), key=lambda i: scores[i] or 0.0)
                        results = [
                            JevResult(scores[i], "scored", "rm_score", "") for i in range(len(scores))
                        ]
                        return best, results
            except Exception as exc:  # noqa: BLE001
                logger.warning("Jev score_best failed, falling back to per-candidate scoring: %s", exc)

        results = [self.score(image_bytes, text, category) for text in valid]
        usable = [(i, r.score) for i, r in enumerate(results) if r.usable and r.score is not None]
        if not usable:
            return -1, results
        best = max(usable, key=lambda pair: pair[1])[0]
        return best, results


_jev_service: Optional[JevService] = None
_jev_lock = threading.Lock()


def get_jev_service() -> JevService:
    """Thread-safe singleton for the local Jev client."""
    global _jev_service
    if _jev_service is None:
        with _jev_lock:
            if _jev_service is None:
                _jev_service = JevService()
    return _jev_service


__all__ = [
    "JevResult",
    "JevService",
    "extract_score",
    "extract_systemone_score",
    "get_jev_service",
    "paddleocr_installed",
    "render_candidate_image",
]
