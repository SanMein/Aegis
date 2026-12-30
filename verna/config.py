from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

VERSION = "0.1.0"
APP_NAME = "Verna / Βέρνα"


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"Переменная {name} должна содержать целое число") from exc


def env_ids(name: str, defaults: tuple[int, ...]) -> tuple[int, ...]:
    value = os.getenv(name)
    if value is None or not value.strip():
        return defaults
    try:
        return tuple(dict.fromkeys(int(item.strip()) for item in value.split(",") if item.strip()))
    except ValueError as exc:
        raise ValueError(f"Переменная {name} должна содержать ID через запятую") from exc


@dataclass(frozen=True, slots=True)
class TicketType:
    key: str
    title: str
    prefix: str
    color: int
    emoji: str
    description: str


TICKET_TYPES: dict[str, TicketType] = {
    "admin_complaint": TicketType("admin_complaint", "Административная жалоба", "🛡・а-жалоба", 0xD94B4B, "🛡️", "Обращение по поводу действий должностных лиц, командного состава или сотрудников контрольных органов."),
    "op_complaint": TicketType("op_complaint", "Оперативная жалоба", "👤・о-жалоба", 0xD98A36, "👤", "Обращение по поводу действий оперативного состава ЧВК «MSF-043»."),
    "application": TicketType("application", "Заявление", "📑・заявление", 0xC58B35, "📑", "Заявление по вопросам должности, перевода, формирования, позывного или иной внутренней процедуры."),
    "suggestion": TicketType("suggestion", "Идея-предложение", "💡・идея", 0x45A66B, "💡", "Предложение по развитию структуры, документации, технической инфраструктуры или внутренних процедур Компании."),
    "registration": TicketType("registration", "Регистрация", "📝・регистрация", 0x4C83C3, "📝", "Регистрация нового участника ЧВК «MSF-043»."),
    "diplomacy": TicketType("diplomacy", "Дипломатическое обращение", "🤝・дипломатия", 0xB99A43, "🤝", "Обращение внешней организации по вопросам партнёрства и дипломатического взаимодействия."),
}

TICKET_LIMITS = {
    "diplomacy": 1,
    "admin_complaint": 5,
    "op_complaint": 5,
    "suggestion": 25,
    "application": 3,
    "registration": 999,
}

LEGACY_PREFIXES = {
    "admin_complaint": ("🛡・а-жалоба", "🛡️・а-жалоба", "ажалоба-", "а-жалоба-"),
    "op_complaint": ("👤・о-жалоба", "о-жалоба-", "ожалоба-"),
    "application": ("📑・заявление", "заявление-"),
    "suggestion": ("💡・идея", "идея-"),
    "registration": ("📝・регистрация", "регистрация-"),
    "diplomacy": ("🤝・дипломатия", "дипломатия-"),
}

ADMIN_ROLE_IDS = env_ids(
    "ADMIN_ROLE_IDS",
    (
        1349365796970954833,
        1349365796970954834,
        1529881118764044409,
        1529881200297250898,
        1529881235109707806,
        1353493489526243369,
    ),
)
TICKET_CATEGORY_ID = env_int("TICKET_CATEGORY_ID", 1399869304995971316)
SEND_CHANNEL_ID = env_int("SEND_CHANNEL_ID", 1349365797658824716)
LOG_CHANNEL_ID = env_int("LOG_CHANNEL_ID", 1399890569165275348)
GUILD_ID = env_int("GUILD_ID", 1349365796949856265)
MSF_ROLE_ID = env_int("MSF_ROLE_ID", 1438622602703667290)
TICKET_LIMIT = env_int("TICKET_LIMIT", 1000)
HISTORY_LIMIT = env_int("HISTORY_LIMIT", 10000)
FOOTER_TEXT = os.getenv("FOOTER_TEXT", f"{APP_NAME} · v{VERSION}")
DEFAULT_THUMBNAIL = os.getenv(
    "DEFAULT_THUMBNAIL",
    "https://i.ibb.co/wZ7XHd7h/MSF-Logo-x2048.png",
)
REVIEW_PANEL_CHANNEL_ID = env_int("REVIEW_PANEL_CHANNEL_ID", 1349365797658824714)
REVIEW_SUBMISSION_CHANNEL_ID = env_int("REVIEW_SUBMISSION_CHANNEL_ID", 1587654506701791303)
GD_ROLE_ID = env_int("GD_ROLE_ID", 1349365796970954834)
OD_ROLE_ID = env_int("OD_ROLE_ID", 1349365796970954833)
SKIVR_ROLE_ID = env_int("SKIVR_ROLE_ID", 1529881235109707806)
MSK_OFFSET_HOURS = env_int("MSK_OFFSET_HOURS", 3)
DATA_DIR = Path(os.getenv("DATA_DIR", "data")).expanduser()
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", str(DATA_DIR / "aegis.sqlite3"))).expanduser()
LEGACY_TICKETS_FILE = Path(os.getenv("LEGACY_TICKETS_FILE", "tickets.json")).expanduser()
SYNC_COMMANDS = os.getenv("SYNC_COMMANDS", "true").strip().lower() in {"1", "true", "yes", "on"}
MAX_TRANSCRIPT_BYTES = 7 * 1024 * 1024


def safe_channel_part(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9а-яё_-]+", "-", value.lower(), flags=re.IGNORECASE)
    return normalized.strip("-_")[:45] or "user"
