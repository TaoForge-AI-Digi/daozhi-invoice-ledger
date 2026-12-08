#!/usr/bin/env python3
"""Ablation evaluation: does the local Jev gate actually improve delivery quality?

The contest asks for evidence that the local mini model contributes.  This
script runs the *same* batch through the real HTTP pipeline twice -- once with
the local MiniCPM-OCR-Jev quality gate ON and once OFF -- and compares:

* ``closure_rate``        fraction of invoices that satisfy the delivery contract
* ``pending_rate``        fraction still held for human confirmation
* ``fields_complete``     fraction of required fields present across the batch
* ``balance_ok``          fraction whose amount + tax == total
* ``jev_scored``          fraction where Jev actually returned a score
* (with ground truth) ``field_accuracy``, ``missing_recall``, ``false_delivery``

Usage
-----
    python scripts/eval_ablation.py \
        --images ../example/03_InvoiceDatasets_FuxiJia/InvoiceDatasets-master \
        --limit 3 \
        --api http://127.0.0.1:18080 \
        --out ablation_report.json

Ground truth (optional) is a JSON file::

    {"vat_0001.jpg": {"invoice_number": "1100162130", "total_with_tax": "5560.02"}, ...}

``false_delivery`` = an invoice the pipeline marked CONFIRMED / approved while a
ground-truth field is actually wrong.  That is the number the Jev gate is meant
to reduce: fewer confidently-wrong deliveries.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

REQUIRED_FIELDS = (
    "invoice_number",
    "issue_date",
    "buyer_name",
    "seller_name",
    "item_name",
    "total_with_tax",
)
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".pdf"}


def _post_json(client: httpx.Client, url: str, payload: dict) -> dict:
    resp = client.post(url, json=payload)
    resp.raise_for_status()
    return resp.json()


def set_jev(client: httpx.Client, api: str, enabled: bool, mode: str = "systemone") -> None:
    _post_json(
        client,
        f"{api}/api/settings/jev/configure",
        {
            "enabled": enabled,
            "endpoint": "http://127.0.0.1:18498",
            "mode": mode,
            "model": "minicpm-ocr-jev",
            "threshold": 0.5,
            "timeout": 60.0,
        },
    )


def collect_images(images_dir: Path, limit: Optional[int]) -> List[Path]:
    files = sorted(p for p in images_dir.iterdir() if p.suffix.lower() in IMAGE_EXT)
    return files[:limit] if limit else files


def run_batch(
    client: httpx.Client,
    api: str,
    images: List[Path],
    goal: str,
    timeout_s: int = 600,
) -> Dict[str, Any]:
    """Create a task, run the agent, wait, then return the finished task detail."""
    files = [("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in images]
    resp = client.post(
        f"{api}/api/tasks",
        data={"goal": goal, "created_by": "eval"},
        files=files,
        timeout=120.0,
    )
    resp.raise_for_status()
    task = resp.json()
    task_id = task["id"]

    client.post(f"{api}/api/tasks/{task_id}/run", timeout=60.0).raise_for_status()

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        detail = client.get(f"{api}/api/tasks/{task_id}", timeout=60.0).json()
        if detail["status"] != "解析中":
            return detail
        time.sleep(2.0)
    raise TimeoutError(f"task {task_id} did not finish within {timeout_s}s")


def fetch_invoice(client: httpx.Client, api: str, invoice_id: int) -> dict:
    return client.get(f"{api}/api/invoices/{invoice_id}", timeout=60.0).json()


def _dec(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def score_batch(
    client: httpx.Client,
    api: str,
    detail: Dict[str, Any],
    gt: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    invoices = detail.get("invoices", [])
    total = len(invoices)
    if total == 0:
        return {"total": 0}

    complete_fields = 0
    balance_ok = 0
    jev_scored = 0
    confirmed = 0
    field_hits = 0
    field_total = 0
    missing_hits = 0
    missing_total = 0
    false_delivery = 0

    for brief in invoices:
        inv = fetch_invoice(client, api, brief["id"])
        present = sum(1 for f in REQUIRED_FIELDS if inv.get(f) not in (None, ""))
        complete_fields += present
        if present == len(REQUIRED_FIELDS):
            pass

        amount, tax, total_amt = (_dec(inv.get("amount")), _dec(inv.get("tax_amount")), _dec(inv.get("total_with_tax")))
        if amount is not None and tax is not None and total_amt is not None:
            if abs((amount + tax) - total_amt) <= 0.02:
                balance_ok += 1

        if str(inv.get("jev_verdict") or "").lower() == "scored":
            jev_scored += 1

        status = inv.get("status")
        if status in ("已确认", "已报销", "未报销"):
            confirmed += 1

        truth = gt.get(brief["file_name"])
        if truth:
            row_ok = True
            for key, expected in truth.items():
                actual = inv.get(key)
                if key in ("amount", "tax_amount", "total_with_tax"):
                    a, e = _dec(actual), _dec(expected)
                    ok = a is not None and e is not None and abs(a - e) <= 0.02
                else:
                    ok = str(actual or "").strip() == str(expected or "").strip()
                field_total += 1
                if ok:
                    field_hits += 1
                else:
                    row_ok = False
            # Missing recall: did we at least fail loudly instead of silently?
            missing_total += 1
            if row_ok or status not in ("已确认", "已报销", "未报销"):
                missing_hits += 1
            if status in ("已确认", "已报销", "未报销") and not row_ok:
                false_delivery += 1

    metrics: Dict[str, Any] = {
        "total": total,
        "closure_rate": round(detail.get("ready_count", 0) / total, 4),
        "pending_rate": round(detail.get("pending_count", 0) / total, 4),
        "confirmed_rate": round(confirmed / total, 4),
        "fields_complete": round(complete_fields / (total * len(REQUIRED_FIELDS)), 4),
        "balance_ok": round(balance_ok / total, 4),
        "jev_scored": round(jev_scored / total, 4),
        "agent_complete": bool(detail.get("agent_complete")),
        "task_status": detail.get("status"),
    }
    if field_total:
        metrics["field_accuracy"] = round(field_hits / field_total, 4)
        metrics["missing_recall"] = round(missing_hits / missing_total, 4)
        metrics["false_delivery_rate"] = round(false_delivery / total, 4)
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(description="Jev on/off ablation over a real batch")
    parser.add_argument("--images", required=True, help="Directory of invoice images")
    parser.add_argument("--limit", type=int, default=None, help="Max images per run")
    parser.add_argument("--api", default="http://127.0.0.1:18080")
    parser.add_argument("--gt", default=None, help="Optional ground-truth JSON")
    parser.add_argument("--out", default="ablation_report.json")
    parser.add_argument("--jev-mode", default="systemone")
    args = parser.parse_args()

    images_dir = Path(args.images)
    if not images_dir.is_dir():
        print(f"[!] images dir not found: {images_dir}", file=sys.stderr)
        return 2
    images = collect_images(images_dir, args.limit)
    if not images:
        print("[!] no images found", file=sys.stderr)
        return 2

    gt: Dict[str, Dict[str, Any]] = {}
    if args.gt:
        gt = json.loads(Path(args.gt).read_text(encoding="utf-8"))

    print(f"[*] batch = {len(images)} files from {images_dir}")
    report: Dict[str, Any] = {"batch": [p.name for p in images], "configs": {}}

    with httpx.Client(timeout=120.0) as client:
        for label, enabled in (("jev_off", False), ("jev_on", True)):
            print(f"\n[*] === {label} (Jev enabled={enabled}) ===")
            set_jev(client, args.api, enabled, args.jev_mode)
            detail = run_batch(client, args.api, images, f"消融评测 {label}")
            metrics = score_batch(client, args.api, detail, gt)
            report["configs"][label] = {"task_id": detail["id"], "metrics": metrics}
            print(json.dumps(metrics, ensure_ascii=False, indent=2))

    keys = ["closure_rate", "pending_rate", "confirmed_rate", "fields_complete", "balance_ok", "jev_scored"]
    if "field_accuracy" in report["configs"].get("jev_on", {}).get("metrics", {}):
        keys += ["field_accuracy", "missing_recall", "false_delivery_rate"]

    print("\n=== 对比 ===")
    print(f"{'metric':<22}{'jev_off':>10}{'jev_on':>10}")
    for k in keys:
        off = report["configs"]["jev_off"]["metrics"].get(k, "-")
        on = report["configs"]["jev_on"]["metrics"].get(k, "-")
        print(f"{k:<22}{str(off):>10}{str(on):>10}")

    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[*] report written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
