"""Runtime configuration (env-driven). Nothing secret is hard-coded for production use."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _ids(name: str) -> set[int]:
    raw = os.environ.get(name, "")
    return {int(x) for x in raw.replace(";", ",").split(",") if x.strip().lstrip("-").isdigit()}


DB_PATH = Path(os.environ.get("HUB_DB_PATH", BASE_DIR / "storage" / "3dhub.sqlite3"))
UPLOAD_DIR = Path(os.environ.get("HUB_UPLOAD_DIR", BASE_DIR / "storage" / "uploads"))
PRODUCT_PHOTOS_DIR = BASE_DIR / "product_photos"          # original photos — never modified
MEDIA_DIR = Path(os.environ.get("HUB_MEDIA_DIR", BASE_DIR / "storage" / "media"))  # public images uploaded in admin
MAX_IMAGE_BYTES = 15 * 1024 * 1024
WEB_DIR = BASE_DIR / "web"

PUBLIC_BASE_URL = os.environ.get("HUB_PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

SITE_NAME = "PrinterOk"

# Seed accounts. They are created ONLY when a password is given explicitly in .env — there is no public default password.
# The recommended way to create the owner account is the CLI: python -m app.manage create-admin --email ...
ADMIN_EMAIL = os.environ.get("HUB_ADMIN_EMAIL", "admin@printerok.local")
ADMIN_PASSWORD = os.environ.get("HUB_ADMIN_PASSWORD", "")
SUPPLIER_EMAIL = os.environ.get("HUB_SUPPLIER_EMAIL", "supplier@printerok.local")
SUPPLIER_PASSWORD = os.environ.get("HUB_SUPPLIER_PASSWORD", "")
# Passwords that were published in earlier README versions; accounts still using them are flagged in the admin panel.
KNOWN_DEFAULT_PASSWORDS = ("admin123", "supplier123")

SESSION_DAYS = 30
COOKIE_SECURE = os.environ.get("HUB_COOKIE_SECURE", "0") == "1"

# Uploads
MAX_UPLOAD_BYTES = int(os.environ.get("HUB_MAX_UPLOAD_MB", "100")) * 1024 * 1024
MAX_FILES_PER_UPLOAD = 10

# Telegram (closed owner + supplier group)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
TELEGRAM_OWNER_IDS = _ids("TELEGRAM_OWNER_IDS")
TELEGRAM_SUPPLIER_IDS = _ids("TELEGRAM_SUPPLIER_IDS")


def telegram_configured() -> bool:
    return bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)


def telegram_bot_ready() -> bool:
    """Private chat with the owner (AI Admin) needs only the bot token; group notifications also need TELEGRAM_CHAT_ID."""
    return bool(TELEGRAM_BOT_TOKEN)


# Telegram AI Admin: the language model only chooses a tool and its arguments; every write is a server operation the owner confirms.
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_MODEL = "openrouter/free"
OPENROUTER_TRANSCRIPTION_MODEL = os.environ.get("HUB_OPENROUTER_TRANSCRIPTION_MODEL", "").strip()
MAX_VOICE_BYTES = 4 * 1024 * 1024
MAX_VOICE_SECONDS = 120
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
AI_MODEL = os.environ.get("HUB_AI_MODEL", "claude-opus-5-5")
AI_EFFORT = os.environ.get("HUB_AI_EFFORT", "medium")
