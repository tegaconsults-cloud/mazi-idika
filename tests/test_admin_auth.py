"""Tests for admin route authentication.

Verifies:
- No X-Admin-Key header → 403
- Wrong key → 403
- Correct key → 200
- Production mode with no key configured → 403 on all requests
- Development mode with no key configured → 200 (dev bypass)
"""

import pytest
from unittest.mock import patch
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.core.config import settings


ADMIN_ROUTES = [
    "/api/v1/admin/overview",
    "/api/v1/admin/businesses",
    "/api/v1/admin/transactions",
    "/api/v1/admin/analytics",
    "/api/v1/admin/audit",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ADMIN_ROUTES)
async def test_admin_requires_key(route):
    """Every admin route returns 403 when no key is provided."""
    with patch.object(settings, "ADMIN_API_KEY", "real-secret-key"), \
         patch.object(settings, "APP_ENV", "production"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(route)
    assert resp.status_code == 403, f"{route} should be 403 with no key"


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ADMIN_ROUTES)
async def test_admin_rejects_wrong_key(route):
    """Wrong X-Admin-Key returns 403."""
    with patch.object(settings, "ADMIN_API_KEY", "real-secret-key"), \
         patch.object(settings, "APP_ENV", "production"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(route, headers={"X-Admin-Key": "wrong-key"})
    assert resp.status_code == 403, f"{route} should be 403 with wrong key"


@pytest.mark.asyncio
async def test_admin_overview_accepts_correct_key():
    """Correct X-Admin-Key reaches the route handler (returns 200, not 403)."""
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
    from app.models.base import Base
    from app.core.database import get_db_dep

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db_dep] = override_db

    with patch.object(settings, "ADMIN_API_KEY", "real-secret-key"), \
         patch.object(settings, "APP_ENV", "production"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/admin/overview",
                headers={"X-Admin-Key": "real-secret-key"},
            )

    app.dependency_overrides.pop(get_db_dep, None)
    await engine.dispose()
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_admin_production_no_key_configured_always_403():
    """Production with no ADMIN_API_KEY set → every request is 403."""
    with patch.object(settings, "ADMIN_API_KEY", ""), \
         patch.object(settings, "APP_ENV", "production"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/admin/overview",
                headers={"X-Admin-Key": "anything"},
            )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_admin_development_no_key_allows_through():
    """Development with no ADMIN_API_KEY set → request passes through."""
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
    from app.models.base import Base
    from app.core.database import get_db_dep

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db_dep] = override_db

    with patch.object(settings, "ADMIN_API_KEY", ""), \
         patch.object(settings, "APP_ENV", "development"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/admin/overview")

    app.dependency_overrides.pop(get_db_dep, None)
    await engine.dispose()
    assert resp.status_code == 200, (
        f"Dev mode with no key should allow through, got {resp.status_code}: {resp.text}"
    )
