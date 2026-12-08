"""Agent orchestration for the Task (batch) layer.

The "agent" in this contest entry is deliberately *not* a chatbot.  It is the
execution engine that turns a user goal + a batch of receipts into a checked
ledger, and the contest requires the local MiniCPM model to actually drive the
*completion judgement*.  That judgement lives here:

1. ``run_task`` walks every invoice in the batch and runs the existing
   recognition pipeline (MiniCPM-OCR 1.0 / PaddleOCR / PDF text layer) plus the
   local MiniCPM-OCR-Jev quality gate.
2. ``refresh_task_snapshot`` re-reads the batch and checks each invoice against
   the delivery contract (fields present / amounts balanced / nothing pending /
   Jev score above the floor).
3. The result drives the next action: ``agent_complete=True`` only when the
   contract is satisfied; otherwise the batch stays "待审核" with the exact
   violations recorded for a human to review.

Human approval (``approved``) is a separate, later step and is never conflated
with ``agent_complete``.
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceStatus
from app.models.task import Task, TaskStatus

logger = logging.getLogger(__name__)

# Fields that must be present for an invoice to count as "ready" when the
# contract does not override the list.
DEFAULT_REQUIRED_FIELDS: tuple[str, ...] = (
    "invoice_number",
    "issue_date",
    "buyer_name",
    "seller_name",
    "item_name",
    "total_with_tax",
)

_MONEY_FIELDS = ("amount", "tax_amount", "total_with_tax")


def _as_decimal(value: Any) -> Optional[Decimal]:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _fmt_time() -> str:
    return datetime.utcnow().strftime("%H:%M:%S")


def evaluate_invoice(invoice: Invoice, contract: Dict[str, Any]) -> List[str]:
    """Return the list of contract violations for one invoice (empty = ready)."""
    violations: List[str] = []

    required = contract.get("require_fields") or list(DEFAULT_REQUIRED_FIELDS)
    missing = [f for f in required if getattr(invoice, f, None) in (None, "")]
    if missing:
        violations.append("缺少字段: " + ", ".join(missing))

    # Nothing pending: a review-required invoice is not deliverable.
    if invoice.status == InvoiceStatus.REVIEWING:
        violations.append("状态待审核（存在冲突或低置信度）")
    elif invoice.status in (InvoiceStatus.UPLOADED, InvoiceStatus.PROCESSING):
        violations.append("尚未解析完成")

    # Amount must balance: amount + tax == total_with_tax (within tolerance).
    if contract.get("require_balanced", True):
        amount = _as_decimal(getattr(invoice, "amount", None))
        tax = _as_decimal(getattr(invoice, "tax_amount", None))
        total = _as_decimal(getattr(invoice, "total_with_tax", None))
        if amount is not None and tax is not None and total is not None:
            tolerance = _as_decimal(contract.get("balance_tolerance", 0.02)) or Decimal("0.02")
            if abs((amount + tax) - total) > tolerance:
                violations.append(
                    f"金额未对平: {amount} + {tax} != {total}"
                )

    # Local Jev floor (only enforced when an actual score exists).
    min_jev = float(contract.get("min_jev_score", 0.0) or 0.0)
    if min_jev > 0.0 and str(invoice.jev_verdict or "").lower() == "scored":
        score = _as_decimal(invoice.jev_score)
        if score is not None and float(score) < min_jev:
            violations.append(f"Jev 判卷分 {float(score):.2f} < 下限 {min_jev:.2f}")

    return violations


async def _load_task_invoices(db: AsyncSession, task_id: int) -> List[Invoice]:
    rows = await db.execute(
        select(Invoice).where(Invoice.task_id == task_id).order_by(Invoice.id.asc())
    )
    return list(rows.scalars().all())


def _contract_of(task: Task) -> Dict[str, Any]:
    return dict(task.deliverable_contract or {})


async def refresh_task_snapshot(db: AsyncSession, task: Task) -> Dict[str, Any]:
    """Recompute counts/totals/violations and update ``task.agent_complete``."""
    invoices = await _load_task_invoices(db, task.id)
    contract = _contract_of(task)

    total_amount = Decimal("0.00")
    total_tax = Decimal("0.00")
    total_with_tax = Decimal("0.00")
    ready = 0
    processed = 0
    pending = 0
    per_invoice: List[Dict[str, Any]] = []
    engines: Dict[str, int] = {}

    for inv in invoices:
        violations = evaluate_invoice(inv, contract)
        is_ready = not violations
        if is_ready:
            ready += 1
        if inv.status in (
            InvoiceStatus.CONFIRMED,
            InvoiceStatus.REIMBURSED,
            InvoiceStatus.NOT_REIMBURSED,
            InvoiceStatus.REVIEWING,
        ):
            processed += 1
        if not is_ready:
            pending += 1

        total_amount += _as_decimal(inv.amount) or Decimal("0.00")
        total_tax += _as_decimal(inv.tax_amount) or Decimal("0.00")
        total_with_tax += _as_decimal(inv.total_with_tax) or Decimal("0.00")

        if inv.ocr_engine:
            engines[inv.ocr_engine] = engines.get(inv.ocr_engine, 0) + 1

        per_invoice.append(
            {
                "id": inv.id,
                "file_name": inv.file_name,
                "ready": is_ready,
                "violations": violations,
                "jev_score": float(_as_decimal(inv.jev_score) or 0) if inv.jev_score is not None else None,
                "jev_verdict": inv.jev_verdict,
                "ocr_engine": inv.ocr_engine,
            }
        )

    task.total_invoices = len(invoices)
    task.processed_count = processed
    task.ready_count = ready
    task.pending_count = pending
    task.total_amount = total_amount
    task.total_tax = total_tax
    task.total_with_tax = total_with_tax

    # The delivery contract gate: every invoice must satisfy it.
    complete = bool(invoices) and pending == 0 and ready == len(invoices)
    task.agent_complete = complete

    # Derive the workflow status, but never override a human decision.
    if task.status not in (TaskStatus.APPROVED.value, TaskStatus.REJECTED.value):
        if complete:
            derived = TaskStatus.AGENT_DONE
        elif not invoices or processed == 0:
            derived = TaskStatus.DRAFT
        elif processed < len(invoices):
            derived = TaskStatus.RUNNING
        else:
            derived = TaskStatus.AGENT_DONE
        task.status = derived.value

    contract_violations = [
        {"invoice_id": item["id"], "file_name": item["file_name"], "violations": item["violations"]}
        for item in per_invoice
        if item["violations"]
    ]
    task.verification = {
        "checked_at": datetime.utcnow().isoformat(timespec="seconds"),
        "contract": contract,
        "agent_complete": complete,
        "ready": ready,
        "pending": pending,
        "total_invoices": len(invoices),
        "engines": engines,
        "violations": contract_violations,
        "per_invoice": per_invoice,
    }
    task.updated_at = datetime.utcnow()
    return task.verification


async def run_task(task_id: int) -> bool:
    """Background entry: parse every invoice in the batch, then judge the batch.

    Runs one isolated DB session per invoice so a single failure never poisons
    the rest of the batch, mirroring the retry semantics of the legacy
    single-invoice background processor.
    """
    from app.database import async_session_maker
    from app.services.invoice_service import process_invoice

    started = _fmt_time()
    log_lines: List[str] = [f"[{started}] 任务 #{task_id} 开始执行"]

    async with async_session_maker() as db:
        task = await db.get(Task, task_id)
        if not task:
            logger.error("Task %s not found", task_id)
            return False
        task.status = TaskStatus.RUNNING.value
        task.agent_complete = False
        await db.commit()

    invoices = []
    async with async_session_maker() as db:
        invoices = await _load_task_invoices(db, task_id)
    invoice_ids = [inv.id for inv in invoices]
    log_lines.append(f"批次共 {len(invoice_ids)} 张票据，开始本地识别与判卷")

    ok_count = 0
    for invoice_id in invoice_ids:
        async with async_session_maker() as db:
            try:
                success = await process_invoice(invoice_id, db)
                if success:
                    ok_count += 1
                log_lines.append(
                    f"  - 票据 #{invoice_id}: {'解析完成' if success else '解析失败'}"
                )
            except Exception as exc:  # noqa: BLE001 - one bad invoice must not stop the batch
                logger.exception("Task %s invoice %s crashed", task_id, invoice_id)
                log_lines.append(f"  - 票据 #{invoice_id}: 异常 {exc}")

    async with async_session_maker() as db:
        task = await db.get(Task, task_id)
        if not task:
            return False
        verification = await refresh_task_snapshot(db, task)
        if task.agent_complete:
            task.status = TaskStatus.AGENT_DONE.value
        log_lines.append(
            f"[{_fmt_time()}] 识别完成 {ok_count}/{len(invoice_ids)}，"
            f"契约达成={verification['agent_complete']}，"
            f"待确认 {verification['pending']} 张"
        )
        existing_log = task.agent_log or ""
        task.agent_log = (existing_log + "\n" if existing_log else "") + "\n".join(log_lines)
        await db.commit()

    return True


__all__ = [
    "DEFAULT_REQUIRED_FIELDS",
    "evaluate_invoice",
    "refresh_task_snapshot",
    "run_task",
]
