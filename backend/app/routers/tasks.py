"""Task API: batch of invoices + a goal + a delivery contract + approval loop.

Endpoints
---------
POST   /api/tasks                     create a task and optionally upload files
POST   /api/tasks/{id}/upload         add more files to an existing task
POST   /api/tasks/{id}/attach         attach already-uploaded invoice IDs
GET    /api/tasks                     list tasks
GET    /api/tasks/{id}                task detail incl. invoices
POST   /api/tasks/{id}/run            run the agent over the batch
POST   /api/tasks/{id}/approve        admin approval (requires agent_complete)
POST   /api/tasks/{id}/reject         admin rejection with a reason
GET    /api/tasks/{id}/export         export the batch ledger as Excel
"""

import json
import logging
from datetime import datetime
from io import BytesIO
from typing import List, Optional
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from urllib.parse import quote

from app.config import get_settings
from app.database import get_db
from app.models.invoice import Invoice, InvoiceStatus
from app.models.task import Task, TaskStatus
from app.rate_limit import limiter
from app.schemas.task import (
    DeliveryContract,
    TaskApproveRequest,
    TaskCreate,
    TaskDetailResponse,
    TaskInvoiceBrief,
    TaskListResponse,
    TaskRejectRequest,
    TaskResponse,
)
from app.services.agent_service import refresh_task_snapshot, run_task
from app.services.audit_service import get_client_info, log_audit_no_commit

logger = logging.getLogger(__name__)
settings = get_settings()
router = APIRouter()

_REQUIRED_FIELDS_FOR_APPROVAL = (
    "invoice_number",
    "issue_date",
    "total_with_tax",
    "buyer_name",
    "seller_name",
    "item_name",
)


def _parse_contract(raw: Optional[str]) -> dict:
    if not raw:
        return DeliveryContract().model_dump()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"deliverable_contract 不是合法 JSON: {exc}") from exc
    return DeliveryContract.model_validate(data).model_dump()


async def _store_upload(
    db: AsyncSession,
    task: Task,
    file: UploadFile,
) -> Invoice:
    """Validate + persist one uploaded file as an Invoice bound to ``task``."""
    ext = file.filename.split(".")[-1].lower() if file.filename else ""
    if ext not in settings.allowed_extensions:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {ext}")

    content = await file.read()
    if len(content) > settings.max_file_size:
        raise HTTPException(
            status_code=400,
            detail=f"文件过大，最大支持 {settings.max_file_size // 1024 // 1024}MB",
        )

    invoice = Invoice(
        file_name=file.filename or "unknown",
        file_type=ext,
        file_data=content,
        status=InvoiceStatus.UPLOADED,
        task_id=task.id,
    )
    db.add(invoice)
    await db.flush()
    return invoice


async def _task_detail(db: AsyncSession, task: Task) -> TaskDetailResponse:
    rows = await db.execute(
        select(
            Invoice.id,
            Invoice.file_name,
            Invoice.status,
            Invoice.invoice_number,
            Invoice.seller_name,
            Invoice.total_with_tax,
            Invoice.jev_score,
            Invoice.jev_verdict,
            Invoice.ocr_engine,
        )
        .where(Invoice.task_id == task.id)
        .order_by(Invoice.id.asc())
    )
    invoices = [
        TaskInvoiceBrief(
            id=row.id,
            file_name=row.file_name,
            status=row.status.value if hasattr(row.status, "value") else str(row.status),
            invoice_number=row.invoice_number,
            seller_name=row.seller_name,
            total_with_tax=row.total_with_tax,
            jev_score=row.jev_score,
            jev_verdict=row.jev_verdict,
            ocr_engine=row.ocr_engine,
        )
        for row in rows
    ]
    payload = TaskResponse.model_validate(task).model_dump()
    return TaskDetailResponse(**payload, invoices=invoices)


@router.post("", response_model=TaskDetailResponse)
@limiter.limit("20/minute")
async def create_task(
    request: Request,
    background_tasks: BackgroundTasks,
    goal: str = Form(..., description="用户目标"),
    deliverable_contract: Optional[str] = Form(None, description="交付契约 JSON（可选）"),
    created_by: Optional[str] = Form(None),
    files: List[UploadFile] = File(default=[]),
    db: AsyncSession = Depends(get_db),
):
    """Create a reimbursement task and (optionally) upload the batch in one call."""
    contract = _parse_contract(deliverable_contract)

    task = Task(
        goal=goal.strip(),
        deliverable_contract=contract,
        status=TaskStatus.DRAFT.value,
        created_by=created_by,
        total_amount=0,
        total_tax=0,
        total_with_tax=0,
    )
    db.add(task)
    await db.flush()

    client_info = get_client_info(request)
    for file in files:
        await _store_upload(db, task, file)

    await db.flush()
    # Snapshot immediately so the list view shows the right invoice count.
    await refresh_task_snapshot(db, task)

    await log_audit_no_commit(
        db=db,
        entity_type="task",
        entity_id=task.id,
        action="create",
        new_value={"goal": task.goal, "files": len(files), "contract": contract},
        ip_address=client_info.get("ip_address"),
        user_agent=client_info.get("user_agent"),
    )
    await db.commit()
    await db.refresh(task)
    return await _task_detail(db, task)


@router.post("/{task_id}/upload", response_model=TaskDetailResponse)
@limiter.limit("30/minute")
async def upload_to_task(
    task_id: int,
    request: Request,
    files: List[UploadFile] = File(...),
    db: AsyncSession = Depends(get_db),
):
    """Append more files to an existing task."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    for file in files:
        await _store_upload(db, task, file)
    await db.flush()
    await refresh_task_snapshot(db, task)
    await db.commit()
    await db.refresh(task)
    return await _task_detail(db, task)


@router.post("/{task_id}/attach", response_model=TaskDetailResponse)
async def attach_invoices(
    task_id: int,
    invoice_ids: List[int],
    db: AsyncSession = Depends(get_db),
):
    """Attach already-uploaded invoices to a task (moves them into the batch)."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not invoice_ids:
        raise HTTPException(status_code=400, detail="invoice_ids 不能为空")

    rows = await db.execute(select(Invoice).where(Invoice.id.in_(invoice_ids)))
    invoices = list(rows.scalars().all())
    if not invoices:
        raise HTTPException(status_code=404, detail="未找到对应发票")
    for inv in invoices:
        inv.task_id = task.id

    await db.flush()
    await refresh_task_snapshot(db, task)
    await db.commit()
    await db.refresh(task)
    return await _task_detail(db, task)


@router.get("", response_model=TaskListResponse)
async def list_tasks(
    status: Optional[str] = Query(None, description="状态筛选"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    query = select(Task)
    if status:
        query = query.where(Task.status == status)

    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = await db.execute(
        query.order_by(Task.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = [TaskResponse.model_validate(t) for t in rows.scalars().all()]
    return TaskListResponse(items=items, total=total)


@router.get("/{task_id}", response_model=TaskDetailResponse)
async def get_task(task_id: int, db: AsyncSession = Depends(get_db)):
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return await _task_detail(db, task)


@router.post("/{task_id}/run")
@limiter.limit("10/minute")
async def run_task_endpoint(
    task_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Kick off the agent over the batch (runs in the background)."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    count = await db.scalar(
        select(func.count(Invoice.id)).where(Invoice.task_id == task_id)
    ) or 0
    if count == 0:
        raise HTTPException(status_code=400, detail="任务下没有票据，无法执行")

    task.status = TaskStatus.RUNNING.value
    task.agent_complete = False
    task.approved = False
    task.reject_reason = None
    await db.commit()

    background_tasks.add_task(run_task, task_id)
    return {"message": "Agent 已开始处理批次", "task_id": task_id, "invoice_count": count}


@router.post("/{task_id}/approve", response_model=TaskDetailResponse)
async def approve_task(
    task_id: int,
    payload: TaskApproveRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Admin approval. Only allowed once the agent has satisfied the contract."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status == TaskStatus.APPROVED.value:
        raise HTTPException(status_code=400, detail="该任务已通过审核")
    if not task.agent_complete:
        raise HTTPException(
            status_code=400,
            detail="Agent 尚未完成交付契约（存在待确认或缺失字段），不能直接通过审核。",
        )

    # Re-verify against the live data in case it changed after the agent ran.
    verification = await refresh_task_snapshot(db, task)
    if not verification["agent_complete"]:
        await db.commit()
        raise HTTPException(
            status_code=400,
            detail="复核未通过：批次当前已不满足交付契约，请重新执行 Agent 或人工修正。",
        )

    old_status = task.status
    task.approved = True
    task.approved_by = payload.approved_by
    task.approved_at = datetime.utcnow()
    task.status = TaskStatus.APPROVED.value

    invoices = await db.execute(
        select(Invoice).where(Invoice.task_id == task_id)
    )
    for inv in invoices.scalars().all():
        if inv.status == InvoiceStatus.REVIEWING:
            inv.status = InvoiceStatus.CONFIRMED

    client_info = get_client_info(request)
    await log_audit_no_commit(
        db=db,
        entity_type="task",
        entity_id=task_id,
        action="approve",
        old_value={"status": old_status},
        new_value={"status": TaskStatus.APPROVED.value, "approved_by": payload.approved_by},
        ip_address=client_info.get("ip_address"),
        user_agent=client_info.get("user_agent"),
    )
    await db.commit()
    await db.refresh(task)
    return await _task_detail(db, task)


@router.post("/{task_id}/reject", response_model=TaskDetailResponse)
async def reject_task(
    task_id: int,
    payload: TaskRejectRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Admin rejection with a mandatory reason; sends the batch back for fixes."""
    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    old_status = task.status
    task.approved = False
    task.agent_complete = False
    task.status = TaskStatus.REJECTED.value
    task.reject_reason = payload.reason

    client_info = get_client_info(request)
    await log_audit_no_commit(
        db=db,
        entity_type="task",
        entity_id=task_id,
        action="reject",
        old_value={"status": old_status},
        new_value={"status": TaskStatus.REJECTED.value, "reason": payload.reason},
        ip_address=client_info.get("ip_address"),
        user_agent=client_info.get("user_agent"),
    )
    await db.commit()
    await db.refresh(task)
    return await _task_detail(db, task)


@router.get("/{task_id}/export")
@limiter.limit("10/minute")
async def export_task(
    task_id: int,
    request: Request,
    only_ready: bool = Query(False, description="仅导出满足契约的单据"),
    db: AsyncSession = Depends(get_db),
):
    """Export the batch ledger as a 2-sheet Excel (明细 + 交付契约核验)."""
    try:
        import openpyxl
        from openpyxl.styles import Alignment, Border, Font, Side
    except ImportError:
        raise HTTPException(status_code=500, detail="Excel 导出需要安装 openpyxl")

    task = await db.get(Task, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    rows = await db.execute(
        select(Invoice).where(Invoice.task_id == task_id).order_by(Invoice.id.asc())
    )
    invoices = list(rows.scalars().all())
    if only_ready:
        verification = task.verification or {}
        ready_ids = {
            item["id"] for item in verification.get("per_invoice", []) if item.get("ready")
        }
        if ready_ids:
            invoices = [inv for inv in invoices if inv.id in ready_ids]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "台账明细"
    headers = [
        "发票号码", "开票日期", "购买方", "销售方", "项目名称",
        "金额", "税额", "价税合计", "税率", "状态", "归属人",
        "Jev判卷分", "识别引擎", "文件名",
    ]
    header_font = Font(bold=True)
    thin = Side(style="thin")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = header_font
        cell.border = border
        cell.alignment = Alignment(horizontal="center")

    for r, inv in enumerate(invoices, 2):
        data = [
            inv.invoice_number or "",
            str(inv.issue_date) if inv.issue_date else "",
            inv.buyer_name or "",
            inv.seller_name or "",
            inv.item_name or "",
            float(inv.amount) if inv.amount is not None else "",
            float(inv.tax_amount) if inv.tax_amount is not None else "",
            float(inv.total_with_tax) if inv.total_with_tax is not None else "",
            inv.tax_rate or "",
            inv.status.value if hasattr(inv.status, "value") else str(inv.status),
            inv.owner or "",
            float(inv.jev_score) if inv.jev_score is not None else "",
            inv.ocr_engine or "",
            inv.file_name or "",
        ]
        for c, value in enumerate(data, 1):
            cell = ws.cell(row=r, column=c, value=value)
            cell.border = border

    for col in ws.columns:
        width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[col[0].column_letter].width = min(width + 2, 46)

    # Second sheet: the delivery-contract verification evidence.
    ws2 = wb.create_sheet("交付契约核验")
    verification = task.verification or {}
    meta_rows = [
        ("任务目标", task.goal),
        ("任务状态", task.status),
        ("Agent 完成", "是" if task.agent_complete else "否"),
        ("管理员通过", "是" if task.approved else "否"),
        ("票据总数", task.total_invoices),
        ("满足契约", verification.get("ready", "")),
        ("待确认", verification.get("pending", "")),
        ("价税合计", float(task.total_with_tax or 0)),
        ("执行引擎", json.dumps(verification.get("engines", {}), ensure_ascii=False)),
        ("核验时间", verification.get("checked_at", "")),
    ]
    for r, (k, v) in enumerate(meta_rows, 1):
        ws2.cell(row=r, column=1, value=k).font = Font(bold=True)
        ws2.cell(row=r, column=2, value=v)

    start = len(meta_rows) + 2
    ws2.cell(row=start, column=1, value="未通过项").font = Font(bold=True)
    for r, item in enumerate(verification.get("violations", []), start + 1):
        ws2.cell(row=r, column=1, value=item.get("file_name", ""))
        ws2.cell(row=r, column=2, value="; ".join(item.get("violations", [])))
    ws2.column_dimensions["A"].width = 30
    ws2.column_dimensions["B"].width = 70

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    filename = quote(f"任务台账_{task.id}.xlsx")
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


__all__ = ["router"]
