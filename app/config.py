from __future__ import annotations

import os
import re
from dataclasses import dataclass
from dotenv import load_dotenv

from app.texts import DEFAULT_RULES_DATA, DEFAULT_RULES_SCHOOLKID, DEFAULT_RULES_STUDENT

# Local .env must never override platform runtime variables (e.g. Northflank).
load_dotenv(override=False)

CATEGORIES: tuple[str, ...] = (
    "НМТ і вступ",
    "Гуртожиток",
    "Студентське життя",
    "Інше",
)

OPEN_QUESTION_STATUSES: tuple[str, ...] = (
    "Схвалено",
    "Передано студентам",
    "Очікує відповіді",
    "Отримано відповідь",
)

APPROVED_ANSWER_STATUSES: tuple[str, ...] = (
    "Схвалена",
    "Надіслана школяру",
)

DEFAULT_SETTINGS: dict[str, str] = {
    "max_questions_per_day": "5",
    "question_cooldown_seconds": "60",
    "redistribution_hours": "24",
    "wait_days": "5",
    "rules_schoolkid": DEFAULT_RULES_SCHOOLKID,
    "rules_student": DEFAULT_RULES_STUDENT,
    "rules_data": DEFAULT_RULES_DATA,
}


def _clean_env(name: str, default: str = "") -> str:
    val = os.getenv(name, default).strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1].strip()
    return val


def _parse_admin_ids() -> tuple[int, ...]:
    raw = _clean_env("ADMIN_IDS") or _clean_env("ADMIN_ID")
    if not raw:
        return ()
    tokens = re.split(r"[\s,;]+", raw.strip("[]()"))
    ids: list[int] = []
    for token in tokens:
        if token.isdigit():
            uid = int(token)
            if uid not in ids:
                ids.append(uid)
    return tuple(ids)


def _resolve_db_path() -> str:
    path = _clean_env("DATABASE_PATH", "unibridge.db") or "unibridge.db"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


@dataclass(frozen=True)
class Settings:
    """Typed runtime configuration loaded from environment variables."""

    bot_token: str
    db_name: str
    admin_ids: tuple[int, ...]
    port: int | None


def load_settings() -> Settings:
    raw_port = _clean_env("PORT")
    return Settings(
        bot_token=_clean_env("BOT_TOKEN"),
        db_name=_resolve_db_path(),
        admin_ids=_parse_admin_ids(),
        port=int(raw_port) if raw_port.isdigit() else None,
    )


settings = load_settings()
BOT_TOKEN = settings.bot_token
DB_NAME = settings.db_name
ADMIN_IDS = list(settings.admin_ids)
PORT = settings.port
