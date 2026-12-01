"""Business and branch management routes."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_dep
from app.models.business import Business, Branch
from app.models.base import new_uuid

router = APIRouter()


class BusinessCreate(BaseModel):
    name: str
    phone: str
    address: Optional[str] = None
    business_type: Optional[str] = None  # e.g. "provision_store", "pharmacy"


class BusinessUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    business_type: Optional[str] = None


class BranchCreate(BaseModel):
    name: str
    address: Optional[str] = None


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_business(body: BusinessCreate, db: AsyncSession = Depends(get_db_dep)):
    """Create a new business (tenant). Called once during onboarding."""
    biz = Business(
        id=new_uuid(),
        name=body.name,
        phone=body.phone,
        address=body.address,
        business_type=body.business_type,
        plan="free",
        owner_id="system",
    )
    db.add(biz)
    await db.flush()
    return {
        "id": biz.id,
        "name": biz.name,
        "phone": biz.phone,
        "address": biz.address,
        "business_type": biz.business_type,
        "plan": biz.plan,
    }


@router.get("/{business_id}")
async def get_business(business_id: str, db: AsyncSession = Depends(get_db_dep)):
    """Fetch business profile."""
    result = await db.execute(select(Business).where(Business.id == business_id))
    biz = result.scalar_one_or_none()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found")
    return {
        "id": biz.id,
        "name": biz.name,
        "phone": biz.phone,
        "address": biz.address,
        "business_type": biz.business_type,
        "plan": biz.plan,
    }


@router.patch("/{business_id}")
async def update_business(
    business_id: str,
    body: BusinessUpdate,
    db: AsyncSession = Depends(get_db_dep),
):
    """Update business profile."""
    result = await db.execute(select(Business).where(Business.id == business_id))
    biz = result.scalar_one_or_none()
    if not biz:
        raise HTTPException(status_code=404, detail="Business not found")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(biz, field, value)
    await db.flush()
    return {
        "id": biz.id,
        "name": biz.name,
        "phone": biz.phone,
        "address": biz.address,
        "business_type": biz.business_type,
        "plan": biz.plan,
    }


@router.post("/{business_id}/branches", status_code=status.HTTP_201_CREATED)
async def create_branch(
    business_id: str,
    body: BranchCreate,
    db: AsyncSession = Depends(get_db_dep),
):
    """Add a new branch to a business."""
    branch = Branch(
        id=new_uuid(),
        business_id=business_id,
        name=body.name,
        address=body.address,
    )
    db.add(branch)
    await db.flush()
    return {
        "id": branch.id,
        "business_id": branch.business_id,
        "name": branch.name,
        "address": branch.address,
    }


@router.get("/{business_id}/branches")
async def list_branches(business_id: str, db: AsyncSession = Depends(get_db_dep)):
    """List all branches for a business."""
    result = await db.execute(select(Branch).where(Branch.business_id == business_id))
    branches = result.scalars().all()
    return {
        "branches": [
            {"id": b.id, "business_id": b.business_id, "name": b.name, "address": b.address}
            for b in branches
        ],
        "business_id": business_id,
    }
