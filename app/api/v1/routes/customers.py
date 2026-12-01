"""Customer management routes."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_dep
from app.models.business import Branch
from app.models.customer import Customer
from app.models.debt import Debt, DebtStatus
from app.models.transaction import Transaction, TransactionStatus
from app.models.base import new_uuid

router = APIRouter()


class CustomerCreate(BaseModel):
    business_id: Optional[str] = None
    branch_id: Optional[str] = None
    name: str
    phone: Optional[str] = None
    notes: Optional[str] = None


class CustomerUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    notes: Optional[str] = None


def _customer_dict(c: Customer) -> dict:
    return {
        "id": c.id,
        "business_id": c.business_id,
        "name": c.name,
        "phone": c.phone,
        "notes": c.notes,
    }


@router.get("/")
async def list_customers(
    branch_id: Optional[str] = Query(None),
    business_id: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_dep),
):
    """List customers. Accepts branch_id or business_id."""
    resolved_business_id = business_id
    if not resolved_business_id and branch_id:
        result = await db.execute(select(Branch).where(Branch.id == branch_id))
        branch = result.scalar_one_or_none()
        if branch:
            resolved_business_id = branch.business_id

    if not resolved_business_id:
        return {"customers": [], "total": 0}

    stmt = select(Customer).where(Customer.business_id == resolved_business_id)
    if search:
        stmt = stmt.where(func.lower(Customer.name).contains(search.lower()))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = stmt.order_by(Customer.created_at.desc()).limit(limit).offset(offset)
    customers = (await db.execute(stmt)).scalars().all()

    return {
        "customers": [_customer_dict(c) for c in customers],
        "total": total,
    }


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_customer(body: CustomerCreate, db: AsyncSession = Depends(get_db_dep)):
    """Create a customer record."""
    # Resolve business_id from branch_id if needed
    biz_id = body.business_id
    if not biz_id and body.branch_id:
        result = await db.execute(select(Branch).where(Branch.id == body.branch_id))
        branch = result.scalar_one_or_none()
        if branch:
            biz_id = branch.business_id

    if not biz_id:
        raise HTTPException(status_code=400, detail="business_id or branch_id required")

    customer = Customer(
        id=new_uuid(),
        business_id=biz_id,
        name=body.name,
        phone=body.phone,
        notes=body.notes,
    )
    db.add(customer)
    await db.flush()
    return _customer_dict(customer)


@router.get("/{customer_id}")
async def get_customer(customer_id: str, db: AsyncSession = Depends(get_db_dep)):
    """Fetch customer profile with aggregate spend and outstanding debts."""
    result = await db.execute(select(Customer).where(Customer.id == customer_id))
    customer = result.scalar_one_or_none()
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")

    spend_result = await db.execute(
        select(func.sum(Transaction.total_amount)).where(
            Transaction.customer_id == customer_id,
            Transaction.status == TransactionStatus.completed,
        )
    )
    total_spent = spend_result.scalar() or 0.0

    debt_result = await db.execute(
        select(func.sum(Debt.original_amount - Debt.amount_paid)).where(
            Debt.customer_id == customer_id,
            Debt.status != DebtStatus.settled,
        )
    )
    total_outstanding = debt_result.scalar() or 0.0

    return {
        **_customer_dict(customer),
        "total_spent": total_spent,
        "total_outstanding": total_outstanding,
    }


@router.patch("/{customer_id}")
async def update_customer(
    customer_id: str,
    body: CustomerUpdate,
    db: AsyncSession = Depends(get_db_dep),
):
    """Update customer details."""
    result = await db.execute(select(Customer).where(Customer.id == customer_id))
    customer = result.scalar_one_or_none()
    if not customer:
        raise HTTPException(status_code=404, detail="Customer not found")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(customer, field, value)
    await db.flush()
    return _customer_dict(customer)
