"""Admin routes — cross-tenant visibility for platform operators.

Authentication
--------------
Every endpoint requires the `X-Admin-Key` header to match the
`ADMIN_API_KEY` environment variable set in Render.

If ADMIN_API_KEY is empty:
  - development (APP_ENV != production): all requests are allowed with a warning.
  - production: all requests return 403.

This prevents the admin routes from being accidentally left open in
production while still allowing local dev without a key configured.
"""

import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db_dep
from app.models.audit_log import AuditLog
from app.models.business import Business, Branch
from app.models.product import Product
from app.models.transaction import Transaction, TransactionItem, TransactionStatus

logger = logging.getLogger(__name__)
router = APIRouter()

_PLAN_MRR = {"free": 0, "starter": 2000, "growth": 5000, "business": 10000}


# ── Authentication dependency ─────────────────────────────────────────────────

async def require_admin_key(x_admin_key: str = Header(default="")) -> None:
    """
    FastAPI dependency — validates the X-Admin-Key header.

    Raises HTTP 403 if:
    - APP_ENV == "production" and ADMIN_API_KEY is not configured
    - The provided key does not match ADMIN_API_KEY

    Allows through (with a warning) in development when ADMIN_API_KEY is unset.
    """
    configured_key = settings.ADMIN_API_KEY

    if not configured_key:
        if settings.APP_ENV == "production":
            logger.error(
                "Admin route accessed but ADMIN_API_KEY is not set in production. "
                "Set ADMIN_API_KEY in Render environment variables."
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin access not configured.",
            )
        # Development: allow but log a clear warning
        logger.warning(
            "ADMIN_API_KEY not set — admin route allowed (APP_ENV=development only). "
            "This MUST be configured before production use."
        )
        return

    if not x_admin_key or x_admin_key != configured_key:
        logger.warning("Admin route rejected: invalid or missing X-Admin-Key header.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid admin key.",
        )


# ── Routes ────────────────────────────────────────────────────────────────────

@router.get("/overview", dependencies=[Depends(require_admin_key)])
async def admin_overview(db: AsyncSession = Depends(get_db_dep)):
    """Platform-wide KPIs."""
    # Total businesses
    total_biz = (await db.execute(select(func.count(Business.id)))).scalar() or 0

    # DAU: distinct branches with a transaction today
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    dau = (
        await db.execute(
            select(func.count(func.distinct(Transaction.branch_id))).where(
                Transaction.recorded_at >= today_start
            )
        )
    ).scalar() or 0

    # MRR estimate from plan distribution
    plan_result = await db.execute(
        select(Business.plan, func.count(Business.id).label("cnt")).group_by(Business.plan)
    )
    mrr_estimate = sum(
        _PLAN_MRR.get(str(row.plan), 0) * row.cnt for row in plan_result.all()
    )

    # New signups last 30 days
    thirty_ago = datetime.now(timezone.utc) - timedelta(days=30)
    new_signups_30d = (
        await db.execute(
            select(func.count(Business.id)).where(Business.created_at >= thirty_ago)
        )
    ).scalar() or 0

    # Free-to-paid conversion rate
    paid_count = (
        await db.execute(
            select(func.count(Business.id)).where(Business.plan != "free")
        )
    ).scalar() or 0
    free_to_paid_rate = round(paid_count / total_biz, 4) if total_biz else 0.0

    return {
        "total_businesses": total_biz,
        "total_users": total_biz,  # one owner per business until staff mgmt lands
        "dau": dau,
        "mrr_estimate": mrr_estimate,
        "new_signups_30d": new_signups_30d,
        "churned_30d": 0,          # requires churn tracking — Phase 6
        "free_to_paid_rate": free_to_paid_rate,
    }


@router.get("/businesses", dependencies=[Depends(require_admin_key)])
async def admin_businesses(
    limit: int = Query(20, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_dep),
):
    """Paginated business list with branch count and revenue."""
    biz_result = await db.execute(
        select(Business).order_by(Business.created_at.desc()).limit(limit).offset(offset)
    )
    businesses = biz_result.scalars().all()
    rows = []
    for biz in businesses:
        branch_count = (
            await db.execute(
                select(func.count(Branch.id)).where(Branch.business_id == biz.id)
            )
        ).scalar() or 0

        rev_row = await db.execute(
            select(
                func.sum(Transaction.total_amount),
                func.max(Transaction.recorded_at),
            )
            .join(Branch, Branch.id == Transaction.branch_id)
            .where(Branch.business_id == biz.id)
        )
        rev_data = rev_row.one()
        total_revenue = rev_data[0] or 0.0
        last_transaction_at = rev_data[1].isoformat() if rev_data[1] else None

        rows.append({
            "id": biz.id,
            "name": biz.name,
            "phone": biz.phone,
            "plan": biz.plan,
            "branch_count": branch_count,
            "last_transaction_at": last_transaction_at,
            "total_revenue": total_revenue,
        })
    return {"businesses": rows, "limit": limit, "offset": offset}


@router.get("/transactions", dependencies=[Depends(require_admin_key)])
async def admin_transactions(
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_dep),
):
    """Platform-wide transaction feed."""
    result = await db.execute(
        select(
            Transaction.tx_id,
            Transaction.total_amount,
            Transaction.payment_method,
            Transaction.recorded_at,
            Business.name.label("business_name"),
            Branch.name.label("branch_name"),
        )
        .join(Branch, Branch.id == Transaction.branch_id)
        .join(Business, Business.id == Branch.business_id)
        .order_by(Transaction.recorded_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = result.all()
    return {
        "transactions": [
            {
                "tx_id": r.tx_id,
                "business_name": r.business_name,
                "branch_name": r.branch_name,
                "amount": r.total_amount,
                "payment_method": str(r.payment_method),
                "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None,
            }
            for r in rows
        ],
        "limit": limit,
        "offset": offset,
    }


@router.get("/analytics", dependencies=[Depends(require_admin_key)])
async def admin_analytics(db: AsyncSession = Depends(get_db_dep)):
    """Platform-wide analytics."""
    low_stock_result = await db.execute(
        select(func.count(func.distinct(Branch.business_id))).where(
            and_(
                Product.branch_id == Branch.id,
                Product.is_deleted == False,
                Product.quantity <= Product.low_stock_threshold,
            )
        )
    )
    low_stock_businesses = low_stock_result.scalar() or 0

    top_result = await db.execute(
        select(
            TransactionItem.product_name,
            func.sum(TransactionItem.total).label("revenue"),
            func.sum(TransactionItem.quantity).label("units_sold"),
        )
        .join(Transaction, Transaction.tx_id == TransactionItem.transaction_tx_id)
        .where(Transaction.status == TransactionStatus.completed)
        .group_by(TransactionItem.product_name)
        .order_by(func.sum(TransactionItem.total).desc())
        .limit(10)
    )
    top_products = [
        {"name": r.product_name, "revenue": r.revenue, "units_sold": r.units_sold}
        for r in top_result.all()
    ]

    return {
        "message_counts": {},       # requires message log — Phase 3
        "intent_counts": {},        # requires intent log — Phase 3
        "low_stock_businesses": low_stock_businesses,
        "top_products": top_products,
    }


@router.get("/audit", dependencies=[Depends(require_admin_key)])
async def admin_audit(
    business_id: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_dep),
):
    """Paginated audit log with optional filters."""
    stmt = select(AuditLog)
    if business_id:
        stmt = stmt.where(AuditLog.business_id == business_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc)
        except ValueError:
            from datetime import date as _date
            dt_from = datetime.combine(
                _date.fromisoformat(date_from), datetime.min.time()
            ).replace(tzinfo=timezone.utc)
        stmt = stmt.where(AuditLog.created_at >= dt_from)
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc)
        except ValueError:
            from datetime import date as _date
            dt_to = datetime.combine(
                _date.fromisoformat(date_to), datetime.max.time()
            ).replace(tzinfo=timezone.utc)
        stmt = stmt.where(AuditLog.created_at <= dt_to)

    total = (
        await db.execute(select(func.count()).select_from(stmt.subquery()))
    ).scalar() or 0

    stmt = stmt.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
    logs = (await db.execute(stmt)).scalars().all()

    return {
        "audit_logs": [
            {
                "id": log.id,
                "business_id": log.business_id,
                "branch_id": log.branch_id,
                "user_id": log.user_id,
                "action": log.action,
                "resource": log.resource,
                "resource_id": log.resource_id,
                "before_state": log.before_state,
                "after_state": log.after_state,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            for log in logs
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
