import os
from dotenv import load_dotenv

load_dotenv()

def csv_env(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]

DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_NAME = os.getenv("DB_NAME", "stock_tracer")
DB_USER = os.getenv("DB_USER", "stock_tracer")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
SYNC_ENABLED = os.getenv("SYNC_ENABLED", "true").lower() == "true"
SYNC_HOUR = int(os.getenv("SYNC_HOUR", "18"))
SYNC_MINUTE = int(os.getenv("SYNC_MINUTE", "30"))
SYNC_LOOKBACK_DAYS = int(os.getenv("SYNC_LOOKBACK_DAYS", "10"))

SYNC_WORKERS = max(1, min(10, int(os.getenv("SYNC_WORKERS", "5"))))
