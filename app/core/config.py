"""Application configuration — reads from environment variables.

All secrets come from environment variables, never from this file.
In development: create a .env file from .env.example.
In production (Render): set variables in the Render dashboard.
"""

from pydantic_settings import BaseSettings
from typing import List


class Settings(BaseSettings):

    # ── App ───────────────────────────────────────────────────────────────────
    APP_ENV: str = "development"
    SECRET_KEY: str = "change-me-in-production"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days

    # ── Database ──────────────────────────────────────────────────────────────
    # Format: postgresql+asyncpg://user:password@host:5432/dbname?ssl=require
    DATABASE_URL: str = "postgresql+asyncpg://postgres:password@localhost:5432/mazi"

    # ── Supabase ──────────────────────────────────────────────────────────────
    SUPABASE_URL: str = ""
    SUPABASE_ANON_KEY: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""

    # ── CORS ──────────────────────────────────────────────────────────────────
    # In production this is overridden by the CORS_ORIGINS env var in Render.
    # Default includes the deployed Netlify frontend + local dev origins.
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://localhost:5173",
        "https://mazispruce.netlify.app",
        "https://mazi.ng",
        "https://www.mazi.ng",
    ]

    # ── Paystack ──────────────────────────────────────────────────────────────
    PAYSTACK_SECRET_KEY: str = ""
    PAYSTACK_PUBLIC_KEY: str = ""

    # ── Meta WhatsApp Cloud API ───────────────────────────────────────────────
    # Get from: developers.facebook.com → your app → WhatsApp → API Setup
    META_ACCESS_TOKEN: str = ""
    META_PHONE_NUMBER_ID: str = ""
    META_WEBHOOK_VERIFY_TOKEN: str = ""
    # App Secret — used for HMAC-SHA256 webhook signature verification
    # Get from: developers.facebook.com → your app → Settings → Basic → App Secret
    META_APP_SECRET: str = ""
    META_WHATSAPP_BUSINESS_ACCOUNT_ID: str = ""

    # ── AI / LLM ──────────────────────────────────────────────────────────────
    GEMINI_API_KEY: str = ""   # Primary — Gemini 1.5 Flash (Nigerian language support)
    OPENAI_API_KEY: str = ""   # Fallback — GPT-4o-mini + Whisper voice transcription

    # ── Voice / Speech-to-text ────────────────────────────────────────────────
    # ── Admin API ─────────────────────────────────────────────────────────────
    # Secret key required in X-Admin-Key header on all /admin/* routes.
    # Generate: python -c "import secrets; print(secrets.token_hex(32))"
    # Set in Render dashboard — never commit a real value.
    ADMIN_API_KEY: str = ""

    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()
