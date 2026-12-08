#!/usr/bin/env python3
"""Official MiniCPM-OCR 1.0 two-stage pipeline, run inside ``.venv-ocr``.

Stage 1: PP-DocLayoutV3 (PaddlePaddle 3.x / PaddleX) detects document regions
         and determines reading order inside the SDK environment.
Stage 2: each cropped region is sent over HTTP to the MiniCPM-OCR 1.0
         inference service (llama.cpp / vLLM / Ollama), then assembled into
         document-level Markdown.

The main backend (Python 3.13, lean deps) calls this script via subprocess.

stdin : {
  "input": "/abs/path/to/file.pdf",
  "output_dir": "/abs/tmp/output",
  "run_root": "/abs/tmp/run",
  "layout_dir": "/abs/models/PP-DocLayoutV3_infer",
  "server_url": "http://127.0.0.1:18499",
  "model": "minicpm-ocr",
  "device": "cpu",
  "max_model_len": 8192
}
stdout (last line): {"ok": true, "markdown": "...", "detail": "..."}
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# PaddlePaddle 3.3.x CPU on Windows crashes in oneDNN's PIR attribute
# conversion. Layout detection runs on Paddle, so disable MKLDNN up front.
os.environ["FLAGS_use_mkldnn"] = "0"


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def _collect_markdown(roots: list[Path]) -> str:
    candidates: list[Path] = []
    for root in roots:
        if root.is_dir():
            candidates.extend(root.rglob("*.md"))
    if not candidates:
        return ""
    # Document-level Markdown tends to be the largest / newest artifact.
    candidates.sort(key=lambda path: (path.stat().st_size, path.stat().st_mtime))
    for path in reversed(candidates):
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            return text
    return ""


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

    try:
        request = json.loads(sys.stdin.read() or "{}")
        import paddle

        try:
            paddle.set_flags({"FLAGS_use_mkldnn": False})
        except Exception:  # noqa: BLE001
            pass
        from importlib.resources import files

        from minicpmvocr import load_config, pipelined_run
        from minicpmvocr.layouts.download import ensure_layout_model

        layout_dir = Path(request["layout_dir"])
        layout_dir.mkdir(parents=True, exist_ok=True)
        layout_model = ensure_layout_model(layout_dir)

        config_path = str(files("minicpmvocr").joinpath("configs/minicpmvocr.yaml"))
        cfg = load_config(
            config_path,
            overrides={
                "input": {"file_path": str(request["input"])},
                "engine": {
                    "type": "llamacpp",
                    "server_url": request.get("server_url", "http://127.0.0.1:18499"),
                    "model_name": request.get("model", "minicpm-ocr"),
                    "max_model_len": int(request.get("max_model_len", 8192)),
                },
                "layout": {
                    "model_dir": str(layout_model),
                    "device": request.get("device", "cpu"),
                },
                "pipeline": {
                    "overlap_layout": False,
                    "queue_mode": "serial",
                    "max_workers": 1,
                },
                "run": {"run_root": str(request["run_root"])},
            },
        )
        pipelined_run(cfg)

        meta = cfg.get("_meta", {}) if isinstance(cfg, dict) else {}
        roots = [
            Path(request["run_root"]),
            Path(request["output_dir"]),
        ]
        for key in ("result_json_dir", "output_dir"):
            if meta.get(key):
                roots.append(Path(str(meta[key])))

        markdown = _collect_markdown(roots)
        if not markdown:
            _emit({"ok": False, "markdown": "", "detail": "SDK 未产出 Markdown 文件"})
            return
        _emit({"ok": True, "markdown": markdown, "detail": "官方 SDK 两阶段解析完成"})
    except Exception as exc:  # noqa: BLE001
        _emit({"ok": False, "markdown": "", "detail": f"{type(exc).__name__}: {exc}"[:300]})


if __name__ == "__main__":
    main()
