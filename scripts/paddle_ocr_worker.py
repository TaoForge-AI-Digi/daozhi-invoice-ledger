#!/usr/bin/env python3
"""PaddleOCR worker for the isolated ``.venv-ocr`` (Python 3.12 + Paddle 3.x).

The main backend runs on a lean Python 3.13 venv without PaddlePaddle. When
scanned pages need the PaddleOCR fallback, ``OCRService`` spawns this worker
via subprocess so the heavy Paddle stack never pollutes the main environment.

stdin : {"image": "<base64 PNG>"}
stdout: {"ok": true, "lines": [{"text", "confidence", "bbox", min_x ...}]}
        or {"ok": false, "detail": "..."}

Supports both PaddleOCR 3.x (``predict()`` -> rec_texts/rec_scores) and 2.x.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from io import BytesIO

# PaddlePaddle 3.3.x CPU on Windows crashes in the oneDNN backend with
# "ConvertPirAttribute2RuntimeAttribute not support pir::ArrayAttribute".
# Disable MKLDNN *before* importing paddle / paddleocr.
os.environ["FLAGS_use_mkldnn"] = "0"


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def _as_points(bbox):
    if bbox is None:
        return None
    if hasattr(bbox, "tolist"):
        bbox = bbox.tolist()
    if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
        return None
    points = [p for p in bbox if isinstance(p, (list, tuple)) and len(p) >= 2]
    return points or None


def _line_item(text: str, confidence: float, bbox) -> dict:
    item = {"text": text, "confidence": confidence, "bbox": None}
    points = _as_points(bbox)
    if points:
        xs = [float(p[0]) for p in points]
        ys = [float(p[1]) for p in points]
        min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
        item.update({
            "bbox": points,
            "min_x": min_x, "max_x": max_x,
            "min_y": min_y, "max_y": max_y,
            "center_x": (min_x + max_x) / 2,
            "center_y": (min_y + max_y) / 2,
        })
    return item


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

    try:
        import numpy as np
        from PIL import Image
        import paddle

        try:
            paddle.set_flags({"FLAGS_use_mkldnn": False})
        except Exception:  # noqa: BLE001
            pass
        from paddleocr import PaddleOCR

        request = json.loads(sys.stdin.read() or "{}")
        image = Image.open(BytesIO(base64.b64decode(request["image"]))).convert("RGB")
        array = np.array(image)

        try:
            engine = PaddleOCR(
                lang="ch",
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                enable_mkldnn=False,
            )
        except TypeError:
            engine = PaddleOCR(use_angle_cls=True, lang="ch")

        raw = engine.predict(array) if hasattr(engine, "predict") else engine.ocr(array, cls=True)
        lines: list[dict] = []

        for res in raw or []:
            # PaddleOCR 3.x
            data = None
            if isinstance(res, dict):
                data = res.get("res", res)
            elif hasattr(res, "json"):
                try:
                    payload = res.json
                    data = payload.get("res", payload) if isinstance(payload, dict) else None
                except Exception:  # noqa: BLE001
                    data = None
            if isinstance(data, dict) and data.get("rec_texts"):
                texts = data.get("rec_texts") or []
                scores = data.get("rec_scores") or []
                polys = data.get("rec_polys") or data.get("dt_polys") or []
                for index, text in enumerate(texts):
                    if not text:
                        continue
                    try:
                        conf = float(scores[index]) if index < len(scores) else 0.0
                        conf = conf * 100 if conf <= 1.0 else conf
                    except (TypeError, ValueError):
                        conf = 0.0
                    lines.append(_line_item(str(text), conf, polys[index] if index < len(polys) else None))
                continue

            # PaddleOCR 2.x: [bbox, (text, confidence)]
            if isinstance(res, (list, tuple)) and len(res) >= 2 and isinstance(res[1], (list, tuple)):
                text = res[1][0] if res[1] else None
                if not text:
                    continue
                try:
                    conf = float(res[1][1])
                    conf = conf * 100 if conf <= 1.0 else conf
                except (TypeError, ValueError, IndexError):
                    conf = 0.0
                lines.append(_line_item(str(text), conf, res[0]))

        lines = [item for item in lines if item.get("min_y") is not None]
        lines.sort(key=lambda item: (round(item["min_y"] / 10), item["min_x"]))
        _emit({"ok": True, "lines": lines, "engine": "paddleocr_venv"})
    except Exception as exc:  # noqa: BLE001
        _emit({"ok": False, "detail": f"{type(exc).__name__}: {exc}"[:300]})


if __name__ == "__main__":
    main()
