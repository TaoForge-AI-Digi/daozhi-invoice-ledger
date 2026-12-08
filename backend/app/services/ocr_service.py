"""OCR processing service for invoice images.

Recognition engines (in priority order for scanned pages / images):

1. ``MiniCPM-OCR 1.0 GGUF`` -- local 1.3B multimodal model (llama.cpp), either
   direct vision endpoint or the official two-stage SDK pipeline.
2. ``PaddleOCR`` -- KEPT as the fallback. Both the 2.x API
   (``use_angle_cls`` / ``ocr(..., cls=True)``) and the 3.x API
   (``predict()`` with ``rec_texts`` / ``rec_scores``) are supported, so
   upgrading to PaddlePaddle 3.x on Python 3.13 does not break this service.
   When PaddleOCR is absent from the main venv, an isolated ``.venv-ocr``
   (Python 3.12 + Paddle 3.x) worker is used via subprocess.

Digital PDFs with a usable text layer still bypass OCR entirely.
"""

from __future__ import annotations

import base64
import json
import logging
import subprocess
import threading
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

from app.config import get_settings
from app.services.minicpm_ocr_service import (
    MiniCpmOcrResult,
    get_minicpm_ocr_service,
    resolve_sdk_python,
)
from invoice_core.extract import FieldExtractor, get_field_extractor
from invoice_core.parsers.pdf_text import extract_pdf_text_layer, render_pdf_pages

logger = logging.getLogger(__name__)

_ocr_lock = threading.Lock()

# <workspace>/Invoice-Manager/backend/app/services/ocr_service.py
_REPO_ROOT = Path(__file__).resolve().parents[3]
_PADDLE_WORKER = _REPO_ROOT / "scripts" / "paddle_ocr_worker.py"


@dataclass(frozen=True)
class RecognizeResult:
    """Result of one file recognition pass, including provenance."""

    raw_text: str
    confidence: float
    lines: List[Dict[str, Any]]
    fields_override: Optional[Dict[str, Any]]  # None = let FieldExtractor parse raw_text
    engine: str
    detail: str = ""


class OCRService:
    """Handles local OCR processing (MiniCPM-OCR 1.0 + PaddleOCR fallback)."""

    def __init__(self):
        self._ocr = None
        self._paddle_v3: Optional[bool] = None
        self._init_lock = threading.Lock()

    @property
    def ocr(self):
        """Lazy-load PaddleOCR instance (thread-safe), 2.x/3.x compatible."""
        if self._ocr is None:
            with self._init_lock:
                if self._ocr is None:
                    try:
                        from paddleocr import PaddleOCR
                    except ImportError as exc:
                        raise RuntimeError(
                            "主环境未安装 PaddleOCR。数电 PDF 矢量文字层仍可正常解析；"
                            "扫描件/图片可启用本地 MiniCPM-OCR 1.0，或运行 "
                            "scripts/setup_minicpm_ocr_sdk.sh 建立 Paddle 3.x 独立环境。"
                        ) from exc
                    try:
                        major = int(version("paddleocr").split(".")[0])
                    except (PackageNotFoundError, ValueError, AttributeError):
                        major = 2
                    self._paddle_v3 = major >= 3
                    import logging as log_module

                    log_module.getLogger('ppocr').setLevel(log_module.WARNING)
                    log_module.getLogger('paddlex').setLevel(log_module.WARNING)
                    if self._paddle_v3:
                        # PaddleOCR 3.x renamed the flags and removed cls=True.
                        self._ocr = PaddleOCR(
                            lang='ch',
                            use_doc_orientation_classify=False,
                            use_doc_unwarping=False,
                            use_textline_orientation=False,
                        )
                    else:
                        self._ocr = PaddleOCR(use_angle_cls=True, lang='ch')
                    logger.info("PaddleOCR %s initialized", "3.x" if self._paddle_v3 else "2.x")
        return self._ocr

    # ------------------------------------------------------------------
    # PaddleOCR result normalization (both major versions)
    # ------------------------------------------------------------------

    @staticmethod
    def _bbox_to_list(bbox: Any) -> Optional[List[Any]]:
        if bbox is None:
            return None
        if hasattr(bbox, "tolist"):
            bbox = bbox.tolist()
        if isinstance(bbox, (list, tuple)) and len(bbox) >= 4:
            return list(bbox)
        return None

    def _extract_text_from_result(self, result) -> Tuple[List[str], List[float], List[Dict[str, Any]]]:
        """Extract text, confidences and line metadata from PaddleOCR 2.x output."""
        text_lines: List[str] = []
        confidences: List[float] = []
        line_items: List[Dict[str, Any]] = []

        if not result:
            return text_lines, confidences, line_items

        for item in result:
            if isinstance(item, list) and len(item) >= 2:
                bbox = item[0]
                if isinstance(item[1], tuple) and len(item[1]) >= 2:
                    text, confidence = item[1]
                    if not text:
                        continue
                    conf_score = confidence * 100 if confidence <= 1.0 else confidence
                    text_lines.append(text)
                    confidences.append(conf_score)

                    if isinstance(bbox, list) and len(bbox) >= 4:
                        xs = [p[0] for p in bbox if isinstance(p, (list, tuple)) and len(p) >= 2]
                        ys = [p[1] for p in bbox if isinstance(p, (list, tuple)) and len(p) >= 2]
                        if xs and ys:
                            min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
                            line_items.append({
                                "text": text,
                                "confidence": conf_score,
                                "bbox": bbox,
                                "min_x": min_x, "max_x": max_x,
                                "min_y": min_y, "max_y": max_y,
                                "center_x": (min_x + max_x) / 2,
                                "center_y": (min_y + max_y) / 2,
                            })
        return text_lines, confidences, line_items

    def _extract_v3_result(self, result) -> Tuple[List[str], List[float], List[Dict[str, Any]]]:
        """Extract from PaddleOCR 3.x ``predict()`` results (OCRResult objects)."""
        text_lines: List[str] = []
        confidences: List[float] = []
        line_items: List[Dict[str, Any]] = []

        for res in result or []:
            data: Any = None
            if isinstance(res, dict):
                data = res.get("res", res)
            elif hasattr(res, "json"):
                try:
                    payload = res.json
                    data = payload.get("res", payload) if isinstance(payload, dict) else None
                except Exception:  # noqa: BLE001
                    data = None
            if not isinstance(data, dict):
                continue
            texts = data.get("rec_texts") or []
            scores = data.get("rec_scores") or []
            polys = data.get("rec_polys") or data.get("dt_polys") or []
            for index, text in enumerate(texts):
                if not text:
                    continue
                raw_conf = scores[index] if index < len(scores) else 0.0
                try:
                    conf_score = float(raw_conf) * 100 if float(raw_conf) <= 1.0 else float(raw_conf)
                except (TypeError, ValueError):
                    conf_score = 0.0
                text_lines.append(text)
                confidences.append(conf_score)
                bbox = self._bbox_to_list(polys[index]) if index < len(polys) else None
                if bbox:
                    points = [p for p in bbox if isinstance(p, (list, tuple)) and len(p) >= 2]
                    if points:
                        xs, ys = [float(p[0]) for p in points], [float(p[1]) for p in points]
                        min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
                        line_items.append({
                            "text": text,
                            "confidence": conf_score,
                            "bbox": bbox,
                            "min_x": min_x, "max_x": max_x,
                            "min_y": min_y, "max_y": max_y,
                            "center_x": (min_x + max_x) / 2,
                            "center_y": (min_y + max_y) / 2,
                        })
        return text_lines, confidences, line_items

    def _sort_lines_by_position(self, lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Sort OCR lines by approximate reading order (top-to-bottom, left-to-right)."""
        if not lines:
            return []
        return sorted(lines, key=lambda item: (round(item["min_y"] / 10), item["min_x"]))

    def _run_paddle_inprocess(self, image_array) -> Tuple[List[str], List[float], List[Dict[str, Any]]]:
        engine = self.ocr  # triggers lazy init / raises when missing
        if self._paddle_v3:
            return self._extract_v3_result(engine.predict(image_array))
        result = engine.ocr(image_array, cls=True)
        if result and result[0]:
            result = result[0]
        return self._extract_text_from_result(result)

    def _run_paddle_subprocess(self, image_bytes: bytes) -> Optional[List[Dict[str, Any]]]:
        """Run PaddleOCR 3.x in the isolated .venv-ocr when the main venv lacks it."""
        python = resolve_sdk_python(get_settings().minicpm_ocr_sdk_python)
        if not python or not _PADDLE_WORKER.exists():
            return None
        payload = json.dumps({"image": base64.b64encode(image_bytes).decode("ascii")})
        try:
            proc = subprocess.run(
                [python, str(_PADDLE_WORKER)],
                input=payload,
                text=True,
                capture_output=True,
                timeout=180,
                encoding="utf-8",
                errors="replace",
            )
            output_lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
            if not output_lines:
                logger.debug("PaddleOCR worker no output: %s", (proc.stderr or "")[:200])
                return None
            data = json.loads(output_lines[-1])
            if not data.get("ok"):
                logger.debug("PaddleOCR worker failed: %s", data.get("detail"))
                return None
            return data.get("lines") or []
        except Exception as exc:  # noqa: BLE001
            logger.debug("PaddleOCR worker unavailable: %s", exc)
            return None

    # ------------------------------------------------------------------
    # File-level recognition (used by invoice_service)
    # ------------------------------------------------------------------

    def _extract_pdf_text_layer(self, pdf_data: bytes) -> tuple[str, bool]:
        return extract_pdf_text_layer(pdf_data)

    @staticmethod
    def _page_images(file_data: bytes, file_type: str, dpi: int, max_pages: int) -> List[Image.Image]:
        if file_type == 'pdf':
            try:
                return list(render_pdf_pages(
                    file_data, dpi=dpi, first_page=1, last_page=max(1, max_pages)
                ))
            except TypeError:
                # Older invoice-core builds expose only the full-document signature.
                return list(render_pdf_pages(file_data, dpi=dpi))[: max(1, max_pages)]
        return [Image.open(BytesIO(file_data)).convert('RGB')]

    @staticmethod
    def _png_bytes(image: Image.Image) -> bytes:
        buffer = BytesIO()
        image.convert('RGB').save(buffer, format='PNG')
        return buffer.getvalue()

    def detect_line_boxes(
        self, file_data: bytes, file_type: str
    ) -> Tuple[List[Dict[str, Any]], Tuple[int, int]]:
        """Run PaddleOCR on page 1 purely to obtain character boxes.

        Vision models (MiniCPM-OCR) return structured fields without any
        coordinates, so a scanned or photographed invoice ends up with no
        spatial anchors and the UI can only guess where each field sits. This
        pass supplies real line boxes; the caller matches field values to them.

        Returns:
            (line_items, (page_width, page_height)); line items keep pixel
            coordinates from PaddleOCR, so callers normalize by the page size.
        """
        cfg = get_minicpm_ocr_service().config()
        pages = self._page_images(file_data, file_type, int(cfg["dpi"]), 1)
        if not pages:
            return [], (0, 0)
        page = pages[0].convert('RGB')
        width, height = page.size

        try:
            _, _, items = self._run_paddle_inprocess(np.array(page))
        except Exception as inprocess_err:  # noqa: BLE001
            logger.debug("In-process PaddleOCR unavailable for box detection: %s", inprocess_err)
            items = self._run_paddle_subprocess(self._png_bytes(page))
            if items is None:
                return [], (width, height)

        return self._sort_lines_by_position(items or []), (width, height)

    def _parse_pages_direct(self, pages: List[Image.Image]) -> MiniCpmOcrResult:
        """Direct vision endpoint, one request per page (usually just one)."""
        service = get_minicpm_ocr_service()
        raw_parts: List[str] = []
        merged_fields: Dict[str, Any] = {}
        last: Optional[MiniCpmOcrResult] = None
        for page in pages:
            result = service.parse(self._png_bytes(page), "image/png")
            last = result
            if not result.usable:
                continue
            raw_parts.append(result.raw_text)
            for key, value in result.fields.items():
                if value and not merged_fields.get(key):
                    merged_fields[key] = value
        if not raw_parts:
            return last or MiniCpmOcrResult(False, verdict="empty", detail="本地模型无输出")
        return MiniCpmOcrResult(
            True,
            raw_text="\n".join(raw_parts),
            fields=merged_fields,
            verdict="parsed",
            detail=last.detail if last else "",
        )

    def _paddle_recognize(self, pages: List[Image.Image]) -> RecognizeResult:
        all_text: List[str] = []
        all_confidences: List[float] = []
        all_lines: List[Dict[str, Any]] = []
        engine_used = "paddleocr"

        for image in pages:
            rgb = image.convert('RGB')
            try:
                texts, confidences, items = self._run_paddle_inprocess(np.array(rgb))
            except Exception as inprocess_err:  # noqa: BLE001
                items = self._run_paddle_subprocess(self._png_bytes(rgb))
                if items is None:
                    raise RuntimeError(
                        "图片/扫描件本地识别不可用：主环境缺少 PaddleOCR，独立 .venv-ocr 也不可用。"
                        "请启用本地 MiniCPM-OCR 1.0，或运行 scripts/setup_minicpm_ocr_sdk.sh。"
                        f" 原始错误：{inprocess_err}"
                    ) from inprocess_err
                engine_used = "paddleocr_3_subprocess"
                texts = [str(it.get("text", "")) for it in items]
                confidences = [float(it.get("confidence", 0.0)) for it in items]
            all_text.extend(texts)
            all_confidences.extend(confidences)
            all_lines.extend(items)

        all_lines = self._sort_lines_by_position(all_lines)
        combined_text = "\n".join([line["text"] for line in all_lines] or all_text)
        avg_confidence = sum(all_confidences) / len(all_confidences) if all_confidences else 0.0
        return RecognizeResult(combined_text, avg_confidence, all_lines, None, engine_used)

    def process_file(self, file_data: bytes, file_type: str) -> RecognizeResult:
        """Recognize a whole file, returning text + provenance.

        The returned ``fields_override`` bypasses ``FieldExtractor`` when the
        local model already produced structured JSON fields.
        """
        service = get_minicpm_ocr_service()
        cfg = service.config()

        if file_type == 'pdf':
            text_layer, has_useful_text = self._extract_pdf_text_layer(file_data)
            if has_useful_text:
                logger.info("Using PDF embedded text layer instead of OCR")
                return RecognizeResult(text_layer, 99.0, [], None, "pdf_text_layer")

        pages = self._page_images(file_data, file_type, int(cfg["dpi"]), int(cfg["max_pages"]))
        if not pages:
            raise RuntimeError("无法将文件转换为页面图像")

        if service.is_enabled():
            try:
                if cfg["backend"] == "sdk":
                    result = service.parse_sdk(file_data, file_type)
                    engine = "minicpm_ocr_1_0_sdk"
                else:
                    result = self._parse_pages_direct(pages)
                    engine = "minicpm_ocr_1_0"
                if result.usable:
                    logger.info(
                        "Local MiniCPM-OCR 1.0 recognized invoice via %s (%d chars, %d fields)",
                        engine, len(result.raw_text), len(result.fields),
                    )
                    return RecognizeResult(
                        result.raw_text,
                        90.0,
                        [],
                        result.fields or None,
                        engine,
                        result.detail,
                    )
                logger.info("Local MiniCPM-OCR 1.0 returned %s, falling back", result.verdict)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Local MiniCPM-OCR 1.0 failed, falling back: %s", exc)

        return self._paddle_recognize(pages)

    # ------------------------------------------------------------------
    # Legacy entry points (kept for compatibility with existing callers)
    # ------------------------------------------------------------------

    def process_image(self, image_data: bytes) -> Tuple[str, float, List[Dict[str, Any]]]:
        image = Image.open(BytesIO(image_data)).convert('RGB')
        texts, confidences, items = self._run_paddle_inprocess(np.array(image))
        items = self._sort_lines_by_position(items)
        combined = "\n".join([line["text"] for line in items] or texts)
        avg = sum(confidences) / len(confidences) if confidences else 0.0
        return combined, avg, items

    def process_pdf(self, pdf_data: bytes) -> Tuple[str, float, List[Dict[str, Any]]]:
        text_layer, has_useful_text = self._extract_pdf_text_layer(pdf_data)
        if has_useful_text:
            return text_layer, 99.0, []
        images = self._page_images(pdf_data, 'pdf', 300, 10)
        all_text: List[str] = []
        all_conf: List[float] = []
        all_lines: List[Dict[str, Any]] = []
        for image in images:
            texts, confidences, items = self._run_paddle_inprocess(np.array(image.convert('RGB')))
            all_text.extend(texts)
            all_conf.extend(confidences)
            all_lines.extend(items)
        all_lines = self._sort_lines_by_position(all_lines)
        combined = "\n".join([line["text"] for line in all_lines] or all_text)
        avg = sum(all_conf) / len(all_conf) if all_conf else 0.0
        return combined, avg, all_lines


_ocr_service: Optional[OCRService] = None


def get_ocr_service() -> OCRService:
    """Get thread-safe OCRService singleton."""
    global _ocr_service
    if _ocr_service is None:
        with _ocr_lock:
            if _ocr_service is None:
                _ocr_service = OCRService()
    return _ocr_service


__all__ = [
    "OCRService",
    "RecognizeResult",
    "FieldExtractor",
    "get_ocr_service",
    "get_field_extractor",
]
