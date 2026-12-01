"""Reports and analytics routes."""

from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_dep
from app.models.product import Product
from app.models.transaction import Transaction, TransactionItem, TransactionStatus
from app.models.debt import Debt, DebtStatus

router = APIRouter()


def _parse_period(period: str, date_from: Optional[str], date_to: Optional[str]):
    """Return (from_dt, to_dt, label) for the requested period."""
    now = datetime.now(timezone.utc)
    if date_from and date_to:
        try:
            from_dt = datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc)
        except ValueError:
            from_dt = datetime.combine(date.fromisoformat(date_from), datetime.min.time()).replace(tzinfo=timezone.utc)
        try:
            to_dt = datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc)
        except ValueError:
            to_dt = datetime.combine(date.fromisoformat(date_to), datetime.max.time()).replace(tzinfo=timezone.utc)
        return from_dt, to_dt, "custom"

    if period == "today":
        from_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        to_dt = now
        label = "today"
    elif period == "week":
        from_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        from_dt = from_dt.replace(day=from_dt.day - from_dt.weekday())
        to_dt = now
        label = "week"
    elif period == "month":
        from_dt = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        to_dt = now
        label = "month"
    else:
        from_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        to_dt = now
        label = period
    return from_dt, to_dt, label


@router.get("/summary")
async def get_summary(
    branch_id: str = Query(...),
    period: str = Query("today"),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db_dep),
):
    """Daily/weekly/monthly P&L summary."""
    from_dt, to_dt, label = _parse_period(period, date_from, date_to)

    # Revenue and transaction count
    rev_result = await db.execute(
        select(
            func.sum(Transaction.total_amount),
            func.count(Transaction.tx_id),
        ).where(
            Transaction.branch_id == branch_id,
            Transaction.status == TransactionStatus.completed,
            Transaction.recorded_at >= from_dt,
            Transaction.recorded_at <= to_dt,
        )
    )
    rev_row = rev_result.one()
    revenue = rev_row[0] or 0.0
    tx_count = rev_row[1] or 0

    # Total outstanding debts
    debt_result = await db.execute(
        select(func.sum(Debt.original_amount - Debt.amount_paid)).where(
            Debt.branch_id == branch_id,
            Debt.status != DebtStatus.settled,
        )
    )
    total_debts = debt_result.scalar() or 0.0

    # Low stock count
    low_result = await db.execute(
        select(func.count(Product.id)).where(
            Product.branch_id == branch_id,
            Product.is_deleted == False,
            Product.quantity <= Product.low_stock_threshold,
        )
    )
    low_count = low_result.scalar() or 0

    # Cost of goods sold
    cogs_result = await db.execute(
        select(
            func.sum(TransactionItem.quantity * Product.cost_price)
        )
        .join(Transaction, Transaction.tx_id == TransactionItem.transaction_tx_id)
        .join(Product, Product.id == TransactionItem.product_id)
        .where(
            Transaction.branch_id == branch_id,
            Transaction.status == TransactionStatus.completed,
            Transaction.recorded_at >= from_dt,
            Transaction.recorded_at <= to_dt,
            Product.cost_price.isnot(None),
        )
    )
    cost_of_goods = cogs_result.scalar() or 0.0
    gross_profit = revenue - cost_of_goods

    # Top products
    top_result = await db.execute(
        select(
            TransactionItem.product_name,
            func.sum(TransactionItem.total).label("revenue"),
            func.sum(TransactionItem.quantity).label("units_sold"),
        )
        .join(Transaction, Transaction.tx_id == TransactionItem.transaction_tx_id)
        .where(
            Transaction.branch_id == branch_id,
            Transaction.status == TransactionStatus.completed,
            Transaction.recorded_at >= from_dt,
            Transaction.recorded_at <= to_dt,
        )
        .group_by(TransactionItem.product_name)
        .order_by(func.sum(TransactionItem.total).desc())
        .limit(5)
    )
    top_products = [
        {"name": r.product_name, "revenue": r.revenue, "units_sold": r.units_sold}
        for r in top_result.all()
    ]

    return {
        "period": label,
        "branch_id": branch_id,
        "revenue": revenue,
        "cost_of_goods": cost_of_goods,
        "gross_profit": gross_profit,
        "expenses": 0,
        "net_profit": gross_profit,
        "transactions_count": tx_count,
        "total_debts": total_debts,
        "low_stock_count": low_count,
        "top_products": top_products,
        "slow_products": [],
    }


@router.get("/stock-valuation")
async def stock_valuation(
    branch_id: str = Query(...),
    db: AsyncSession = Depends(get_db_dep),
):
    """Total stock value at cost and sell price."""
    result = await db.execute(
        select(Product).where(
            Product.branch_id == branch_id,
            Product.is_deleted == False,
        )
    )
    products = result.scalars().all()

    total_cost_value = sum(
        (p.cost_price or 0.0) * p.quantity for p in products
    )
    total_sell_value = sum(
        (p.sell_price or 0.0) * p.quantity for p in products
    )
    low_stock_items = [
        {"id": p.id, "name": p.name, "quantity": p.quantity, "threshold": p.low_stock_threshold}
        for p in products if p.quantity <= p.low_stock_threshold
    ]
    out_of_stock_items = [
        {"id": p.id, "name": p.name}
        for p in products if p.quantity == 0
    ]

    return {
        "branch_id": branch_id,
        "total_cost_value": total_cost_value,
        "total_sell_value": total_sell_value,
        "low_stock_items": low_stock_items,
        "out_of_stock_items": out_of_stock_items,
    }


@router.get("/export")
async def export_report(
    branch_id: str = Query(...),
    period: str = Query("month"),
    format: str = Query("pdf"),
):
    """Generate and return a downloadable report file."""
    return {
        "status": "not_implemented",
        "message": "Report export coming in Phase 2.",
        "format": format,
    }


@router.get("/analytics")
async def get_analytics(
    branch_id: str = Query(...),
    period: str = Query("month"),
    db: AsyncSession = Depends(get_db_dep),
):
    """Advanced analytics — payment method breakdown, basket size, trends."""
    # Payment method breakdown
    pm_result = await db.execute(
        select(
            Transaction.payment_method,
            func.count(Transaction.tx_id).label("count"),
            func.sum(Transaction.total_amount).label("total"),
        )
        .where(
            Transaction.branch_id == branch_id,
            Transaction.status == TransactionStatus.completed,
        )
        .group_by(Transaction.payment_method)
    )
    payment_breakdown = {
        str(r.payment_method): {"count": r.count, "total": r.total}
        for r in pm_result.all()
    }

    # Average basket size
    avg_result = await db.execute(
        select(func.avg(Transaction.total_amount)).where(
            Transaction.branch_id == branch_id,
            Transaction.status == TransactionStatus.completed,
        )
    )
    avg_basket_size = avg_result.scalar() or 0.0

    # Daily trend (last 30 days)
    daily_result = await db.execute(
        select(
            func.date(Transaction.recorded_at).label("day"),
            func.sum(Transaction.total_amount).label("revenue"),
            func.count(Transaction.tx_id).label("count"),
        )
        .where(
            Transaction.branch_id == branch_id,
            Transaction.status == TransactionStatus.completed,
        )
        .group_by(func.date(Transaction.recorded_at))
        .order_by(func.date(Transaction.recorded_at).desc())
        .limit(30)
    )
    daily_trend = [
        {"day": str(r.day), "revenue": r.revenue, "count": r.count}
        for r in daily_result.all()
    ]

    return {
        "branch_id": branch_id,
        "payment_breakdown": payment_breakdown,
        "avg_basket_size": avg_basket_size,
        "daily_trend": daily_trend,
    }
