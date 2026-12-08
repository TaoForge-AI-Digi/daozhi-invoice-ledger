"""Pydantic schemas for the Task (batch goal + delivery contract) layer."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class DeliveryContract(BaseModel):
    """Machine-checkable definition of "this batch is done right"."""

    require_fields: List[str] = Field(
        default_factory=lambda: [
            "invoice_number",
            "issue_date",
            "buyer_name",
            "seller_name",
            "item_name",
            "total_with_tax",
        ],
        description="每张票必须具备的字段",
    )
    require_balanced: bool = Field(
        True, description="金额是否必须满足 金额+税额=价税合计（容差见 tolerance）"
    )
    balance_tolerance: float = Field(0.02, description="对平容差（元）")
    max_pending: int = Field(0, description="允许的待确认单据数上限，0=必须全部已确认")
    min_jev_score: float = Field(
        0.0,
        ge=0.0,
        le=1.0,
        description="本地 Jev 判卷分下限，0=不强制（Jev 未启用时不生效）",
    )


class TaskCreate(BaseModel):
    goal: str = Field(..., min_length=1, description="用户目标（自然语言）")
    deliverable_contract: Optional[DeliveryContract] = None
    aggregation: Optional[Dict[str, Any]] = Field(
        None, description="聚合提示，如 {'group_by': 'category'}"
    )
    created_by: Optional[str] = Field(None, description="发起人")


class TaskUpdate(BaseModel):
    goal: Optional[str] = None
    deliverable_contract: Optional[DeliveryContract] = None
    aggregation: Optional[Dict[str, Any]] = None


class TaskApproveRequest(BaseModel):
    approved_by: Optional[str] = Field(None, description="审核人")


class TaskRejectRequest(BaseModel):
    reason: str = Field(..., min_length=1, description="驳回理由")
    rejected_by: Optional[str] = None


class TaskInvoiceBrief(BaseModel):
    id: int
    file_name: str
    status: str
    invoice_number: Optional[str] = None
    seller_name: Optional[str] = None
    total_with_tax: Optional[Decimal] = None
    jev_score: Optional[Decimal] = None
    jev_verdict: Optional[str] = None
    ocr_engine: Optional[str] = None

    class Config:
        from_attributes = True


class TaskResponse(BaseModel):
    id: int
    goal: str
    deliverable_contract: Optional[Dict[str, Any]] = None
    aggregation: Optional[Dict[str, Any]] = None
    status: str
    agent_complete: bool
    approved: bool
    total_invoices: int
    processed_count: int
    ready_count: int
    pending_count: int
    total_amount: Decimal
    total_tax: Decimal
    total_with_tax: Decimal
    verification: Optional[Dict[str, Any]] = None
    created_by: Optional[str] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None
    reject_reason: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TaskDetailResponse(TaskResponse):
    invoices: List[TaskInvoiceBrief] = Field(default_factory=list)


class TaskListResponse(BaseModel):
    items: List[TaskResponse]
    total: int
