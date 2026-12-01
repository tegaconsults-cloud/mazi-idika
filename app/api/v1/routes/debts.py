"""Debts & credit routes."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_dep
from app.models.debt import Debt, DebtStatus
from app.models.base import new_uuid

router = APIRouter()


class DebtCreate(BaseModel):
    branch_id: str
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    amount: float
    description: Optional[str] = None
    sale_tx_id: Optional[str] = None


class DebtSettle(BaseModel):
    amount_paid: float
    payment_method: str = "cash"
    notes: Optional[str] = None


class ReminderSend(BaseModel):
    debt_ids: list[str]
    channel: str = "whatsapp"


def _debt_dict(d: Debt) -> dict:
    return {
        "id": d.id,
        "branch_id": d.branch_id,
        "customer_id": d.customer_id,
        "customer_name": d.customer_name,
        "customer_phone": d.customer_phone,
        "sale_tx_id": d.sale_tx_id,
        "original_amount": d.original_amount,
        "amount_paid": d.amount_paid,
        "outstanding": d.original_amount - d.amount_paid,
        "description": d.description,
        "status": d.status,
    }


@router.get("/")
async def list_debts(
    branch_id: str = Query(...),
    overdue_only: bool = Query(False),
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_dep),
):
    """List outstanding debts for a branch."""
    stmt = select(Debt).where(Debt.branch_id == branch_id)
    if overdue_only:
        stmt = stmt.where(Debt.status != DebtStatus.settled)

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total_rows = (await db.execute(count_stmt)).scalar() or 0

    # Compute total outstanding for non-settled debts
    outstanding_stmt = select(
        func.sum(Debt.original_amount - Debt.amount_paid)
    ).where(
        Debt.branch_id == branch_id,
        Debt.status != DebtStatus.settled,
    )
    total_outstanding = (await db.execute(outstanding_stmt)).scalar() or 0.0

    stmt = stmt.order_by(Debt.created_at.desc()).limit(limit).offset(offset)
    debts = (await db.execute(stmt)).scalars().all()

    return {
        "debts": [_debt_dict(d) for d in debts],
        "total_outstanding": total_outstanding,
        "limit": limit,
        "offset": offset,
    }


@router.post("/remind", status_code=status.HTTP_202_ACCEPTED)
async def send_reminders(body: ReminderSend):
    """Send WhatsApp or SMS reminders to debtors (stub)."""
    return {
        "queued": len(body.debt_ids),
        "channel": body.channel,
        "status": "queued",
    }


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_debt(body: DebtCreate, db: AsyncSession = Depends(get_db_dep)):
    """Create a debt record manually."""
    debt = Debt(
        id=new_uuid(),
        branch_id=body.branch_id,
        customer_id=body.customer_id,
        customer_name=body.customer_name,
        customer_phone=body.customer_phone,
        sale_tx_id=body.sale_tx_id,
        original_amount=body.amount,
        amount_paid=0.0,
        description=body.description,
        status=DebtStatus.pending,
    )
    db.add(debt)
    await db.flush()
    return _debt_dict(debt)


@router.get("/{debt_id}")
async def get_debt(debt_id: str, db: AsyncSession = Depends(get_db_dep)):
    """Fetch a single debt."""
    result = await db.execute(select(Debt).where(Debt.id == debt_id))
    debt = result.scalar_one_or_none()
    if not debt:
        raise HTTPException(status_code=404, detail="Debt not found")
    return _debt_dict(debt)


@router.post("/{debt_id}/settle")
async def settle_debt(
    debt_id: str,
    body: DebtSettle,
    db: AsyncSession = Depends(get_db_dep),
):
    """Record a full or partial payment against a debt."""
    result = await db.execute(select(Debt).where(Debt.id == debt_id))
    debt = result.scalar_one_or_none()
    if not debt:
        raise HTTPException(status_code=404, detail="Debt not found")

    debt.amount_paid += body.amount_paid
    if debt.amount_paid >= debt.original_amount:
        debt.status = DebtStatus.settled
    else:
        debt.status = DebtStatus.partial

    await db.flush()
    return _debt_dict(debt)
