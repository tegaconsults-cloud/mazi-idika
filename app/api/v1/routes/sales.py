"""Sales / transactions routes.

Critical requirement: every transaction has a client-generated tx_id (UUID).
Server uses INSERT ... ON CONFLICT (tx_id) DO NOTHING for idempotent offline sync.
"""

from datetime import date, datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db_dep
from app.models.business import Branch
from app.models.debt import Debt, DebtStatus
from app.models.product import Product
from app.models.transaction import Transaction, TransactionItem, PaymentMethod, TransactionStatus

router = APIRouter()


class SaleItem(BaseModel):
    product_id: str
    quantity: int
    unit_price: float


class SaleCreate(BaseModel):
    tx_id: str
    branch_id: str
    items: List[SaleItem]
    payment_method: str
    customer_id: Optional[str] = None
    customer_name: Optional[str] = None
    notes: Optional[str] = None
    recorded_at: Optional[str] = None


@router.post("/", status_code=status.HTTP_201_CREATED)
async def record_sale(body: SaleCreate, db: AsyncSession = Depends(get_db_dep)):
    """Record a sale. Idempotent — safe to retry after offline sync."""
    # Parse recorded_at
    recorded_dt = datetime.now(timezone.utc)
    if body.recorded_at:
        try:
            recorded_dt = datetime.fromisoformat(body.recorded_at)
        except ValueError:
            pass

    total = sum(i.quantity * i.unit_price for i in body.items)

    try:
        pm = PaymentMethod(body.payment_method)
    except ValueError:
        pm = PaymentMethod.cash

    # Idempotent upsert via dialect-level INSERT ... ON CONFLICT DO NOTHING
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    stmt = pg_insert(Transaction).values(
        tx_id=body.tx_id,
        branch_id=body.branch_id,
        customer_id=body.customer_id,
        customer_name=body.customer_name,
        payment_method=pm,
        status=TransactionStatus.completed,
        total_amount=total,
        notes=body.notes,
        recorded_at=recorded_dt,
    ).on_conflict_do_nothing(index_elements=["tx_id"])

    await db.execute(stmt)
    await db.flush()

    # Check if the row actually got inserted (conflict → already exists)
    existing = (
        await db.execute(select(Transaction).where(Transaction.tx_id == body.tx_id))
    ).scalar_one_or_none()

    if existing and existing.status == TransactionStatus.completed:
        # Deduct stock and create items only if this is a fresh insert
        # We detect freshness by checking for existing items
        existing_items = (
            await db.execute(
                select(TransactionItem).where(
                    TransactionItem.transaction_tx_id == body.tx_id
                )
            )
        ).scalars().all()

        if not existing_items:
            for item in body.items:
                prod_result = await db.execute(
                    select(Product).where(Product.id == item.product_id)
                )
                product = prod_result.scalar_one_or_none()
                if product:
                    product.quantity -= item.quantity

                ti = TransactionItem(
                    transaction_tx_id=body.tx_id,
                    product_id=item.product_id,
                    product_name=product.name if product else item.product_id,
                    quantity=item.quantity,
                    unit_price=item.unit_price,
                    total=item.quantity * item.unit_price,
                )
                db.add(ti)

            if pm == PaymentMethod.credit and body.customer_name:
                debt = Debt(
                    branch_id=body.branch_id,
                    customer_id=body.customer_id,
                    customer_name=body.customer_name,
                    sale_tx_id=body.tx_id,
                    original_amount=total,
                    amount_paid=0.0,
                    status=DebtStatus.pending,
                )
                db.add(debt)

            await db.flush()

    return {
        "tx_id": body.tx_id,
        "status": "recorded",
        "total": total,
        "payment_method": body.payment_method,
        "items_count": len(body.items),
    }


@router.get("/")
async def list_sales(
    branch_id: str = Query(...),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    payment_method: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_dep),
):
    """List sales with filters."""
    stmt = select(Transaction).where(Transaction.branch_id == branch_id)

    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc)
        except ValueError:
            dt_from = datetime.combine(date.fromisoformat(date_from), datetime.min.time()).replace(tzinfo=timezone.utc)
        stmt = stmt.where(Transaction.recorded_at >= dt_from)

    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc)
        except ValueError:
            dt_to = datetime.combine(date.fromisoformat(date_to), datetime.max.time()).replace(tzinfo=timezone.utc)
        stmt = stmt.where(Transaction.recorded_at <= dt_to)

    if payment_method:
        try:
            pm = PaymentMethod(payment_method)
            stmt = stmt.where(Transaction.payment_method == pm)
        except ValueError:
            pass

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = stmt.order_by(Transaction.recorded_at.desc()).limit(limit).offset(offset)
    sales = (await db.execute(stmt)).scalars().all()

    return {
        "sales": [
            {
                "tx_id": s.tx_id,
                "branch_id": s.branch_id,
                "customer_name": s.customer_name,
                "payment_method": s.payment_method,
                "status": s.status,
                "total_amount": s.total_amount,
                "recorded_at": s.recorded_at.isoformat() if s.recorded_at else None,
            }
            for s in sales
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{tx_id}")
async def get_sale(tx_id: str, db: AsyncSession = Depends(get_db_dep)):
    """Fetch a single transaction by tx_id including items."""
    result = await db.execute(
        select(Transaction)
        .where(Transaction.tx_id == tx_id)
        .options(selectinload(Transaction.items))
    )
    tx = result.scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return {
        "tx_id": tx.tx_id,
        "branch_id": tx.branch_id,
        "customer_name": tx.customer_name,
        "payment_method": tx.payment_method,
        "status": tx.status,
        "total_amount": tx.total_amount,
        "notes": tx.notes,
        "recorded_at": tx.recorded_at.isoformat() if tx.recorded_at else None,
        "items": [
            {
                "id": i.id,
                "product_id": i.product_id,
                "product_name": i.product_name,
                "quantity": i.quantity,
                "unit_price": i.unit_price,
                "total": i.total,
            }
            for i in tx.items
        ],
    }


@router.delete("/{tx_id}", status_code=status.HTTP_200_OK)
async def void_sale(
    tx_id: str,
    reason: str = Query(...),
    db: AsyncSession = Depends(get_db_dep),
):
    """Void a sale. Reverses stock deductions and marks transaction voided."""
    result = await db.execute(
        select(Transaction)
        .where(Transaction.tx_id == tx_id)
        .options(selectinload(Transaction.items))
    )
    tx = result.scalar_one_or_none()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")

    tx.status = TransactionStatus.voided

    # Restore stock
    for item in tx.items:
        prod_result = await db.execute(select(Product).where(Product.id == item.product_id))
        product = prod_result.scalar_one_or_none()
        if product:
            product.quantity += item.quantity

    await db.flush()
    return {"tx_id": tx_id, "status": "voided", "reason": reason}
