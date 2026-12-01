"""Product / inventory routes."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from typing import Optional

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_dep
from app.models.product import Product
from app.models.base import new_uuid

router = APIRouter()


class ProductCreate(BaseModel):
    name: str
    category: Optional[str] = None
    cost_price: Optional[float] = None
    sell_price: Optional[float] = None
    quantity: int = 0
    low_stock_threshold: int = 5
    unit: Optional[str] = "unit"
    branch_id: str


class ProductUpdate(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    cost_price: Optional[float] = None
    sell_price: Optional[float] = None
    quantity: Optional[int] = None
    low_stock_threshold: Optional[int] = None
    unit: Optional[str] = None


class StockAdjust(BaseModel):
    quantity_delta: int
    reason: Optional[str] = None


def _product_dict(p: Product) -> dict:
    return {
        "id": p.id,
        "branch_id": p.branch_id,
        "name": p.name,
        "category": p.category,
        "unit": p.unit,
        "cost_price": p.cost_price,
        "sell_price": p.sell_price,
        "quantity": p.quantity,
        "low_stock_threshold": p.low_stock_threshold,
        "is_deleted": p.is_deleted,
    }


@router.get("/")
async def list_products(
    branch_id: str = Query(...),
    category: Optional[str] = Query(None),
    low_stock_only: bool = Query(False),
    search: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0),
    db: AsyncSession = Depends(get_db_dep),
):
    """List products for a branch with optional filters."""
    stmt = select(Product).where(
        Product.branch_id == branch_id,
        Product.is_deleted == False,
    )
    if category:
        stmt = stmt.where(Product.category == category)
    if low_stock_only:
        stmt = stmt.where(Product.quantity <= Product.low_stock_threshold)
    if search:
        stmt = stmt.where(func.lower(Product.name).contains(search.lower()))

    # count
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = stmt.limit(limit).offset(offset)
    products = (await db.execute(stmt)).scalars().all()

    return {
        "products": [_product_dict(p) for p in products],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_product(body: ProductCreate, db: AsyncSession = Depends(get_db_dep)):
    """Create a new product."""
    product = Product(
        id=new_uuid(),
        branch_id=body.branch_id,
        name=body.name,
        category=body.category,
        cost_price=body.cost_price,
        sell_price=body.sell_price,
        quantity=body.quantity,
        low_stock_threshold=body.low_stock_threshold,
        unit=body.unit or "unit",
    )
    db.add(product)
    await db.flush()
    return _product_dict(product)


@router.get("/{product_id}")
async def get_product(product_id: str, db: AsyncSession = Depends(get_db_dep)):
    """Fetch a single product."""
    result = await db.execute(select(Product).where(Product.id == product_id))
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return _product_dict(product)


@router.patch("/{product_id}")
async def update_product(
    product_id: str,
    body: ProductUpdate,
    db: AsyncSession = Depends(get_db_dep),
):
    """Update product details or price."""
    result = await db.execute(select(Product).where(Product.id == product_id))
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(product, field, value)
    await db.flush()
    return _product_dict(product)


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_product(product_id: str, db: AsyncSession = Depends(get_db_dep)):
    """Soft-delete a product."""
    result = await db.execute(select(Product).where(Product.id == product_id))
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    product.is_deleted = True
    await db.flush()
    return


@router.post("/{product_id}/stock")
async def adjust_stock(
    product_id: str,
    body: StockAdjust,
    db: AsyncSession = Depends(get_db_dep),
):
    """Restock or manually adjust stock for a product."""
    result = await db.execute(select(Product).where(Product.id == product_id))
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    product.quantity += body.quantity_delta
    await db.flush()
    return {
        "product_id": product_id,
        "quantity_delta": body.quantity_delta,
        "reason": body.reason,
        "new_quantity": product.quantity,
    }


@router.post("/import")
async def import_products():
    """AI-powered bulk import — coming in Phase 4."""
    return {"status": "not_implemented", "message": "AI import coming in Phase 4."}
