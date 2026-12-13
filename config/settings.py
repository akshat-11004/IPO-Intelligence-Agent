import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def public_enabled() -> bool:
    return os.environ.get("IPO_ENABLE_PUBLIC_FEEDS", "1") == "1"


def subscription_enabled() -> bool:
    return os.environ.get("IPO_ENABLE_IPOS_MARKETS", "0") == "1"


def cache_path() -> Path:
    return Path(os.environ.get("IPO_CACHE_PATH", str(ROOT / "data" / "public.sqlite3")))


def refresh_minutes() -> int:
    try:
        return max(15, int(os.environ.get("IPO_REFRESH_MINUTES", "60")))
    except ValueError:
        return 60
