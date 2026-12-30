from __future__ import annotations

import re
import secrets
import string
from datetime import datetime, timedelta, timezone

from .config import MSK_OFFSET_HOURS

CORPS = (
    "Корпус ударного обеспечения",
    "Корпус разведывательного обеспечения",
    "Корпус медицинского обеспечения",
    "Корпус технического обеспечения",
)

FORMATIONS = (
    "подразделение Universal Strike Force (универсалы)",
    "подразделение Double MilSec (двойная специальность)",
    "взвод Feld Demons (ДРГ, поддержка и прорыв)",
)

EXTERNAL_SUBJECT_OPTIONS = (
    "Нахожусь в штате иного субъекта",
    "Не нахожусь в штате иного субъекта",
)

MSF_ALPHABET = string.ascii_uppercase + string.digits
MSK = timezone(timedelta(hours=MSK_OFFSET_HOURS))


def generate_registration_codes() -> tuple[str, str]:
    parts = [
        "".join(secrets.choice(MSF_ALPHABET) for _ in range(4))
        for _ in range(3)
    ]
    msf_code = f"MSF-{'-'.join(parts)}"
    audit_number = secrets.randbelow(900000) + 100000
    audit_status = secrets.randbelow(10)
    audit_code = f"MSF-D-{audit_number:06d}-{audit_status}"
    return msf_code, audit_code


def validate_callsign(value: str) -> bool:
    return re.fullmatch(r"[А-Яа-яЁё]{2,10}", value.strip()) is not None


def normalize_roblox_username(value: str) -> str | None:
    normalized = value.strip()
    if normalized.startswith("@"):
        normalized = normalized[1:]
    if re.fullmatch(r"[A-Za-z0-9_]{3,20}", normalized) is None:
        return None
    return f"@{normalized}"


def format_registration_time(value: datetime | None = None) -> str:
    registered_at = value.astimezone(MSK) if value is not None else datetime.now(MSK)
    return registered_at.strftime("%H:%M:%S · %d.%m.%Y")
