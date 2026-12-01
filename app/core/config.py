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

    # ── Meta WhatsApp Cloud API (preserved, unchanged) ────────────────────────
    WHATSAPP_TOKEN: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_VERIFY_TOKEN: str = ""

    # ── Twilio WhatsApp ───────────────────────────────────────────────────────
    # From https://console.twilio.com → Account Info
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    # Sandbox: +14155238886  |  Production: your approved sender number
    TWILIO_WHATSAPP_NUMBER: str = ""
    # Random string appended to webhook URL as ?token=<this>
    # Set the same value in Render env vars and Twilio console
    TWILIO_WEBHOOK_SECRET: str = ""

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
