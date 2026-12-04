"""Where Comadre keeps things, its settings (config.toml) and secrets (secrets.env), and the clock.

COMADRE_NOW (ISO date-time, no zone) stands in for the clock: the E2E and `comadre simular` run days in minutes.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BRIDGE = "http://127.0.0.1:3000"  # Hermes' bridge.js, unless whatsapp.bridge_port says otherwise
WEEKDAYS = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7}
DAY_NAMES = ["", "lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


class ConfigError(Exception):
    """Something the person running Comadre has to fix; its text is for them, in Spanish."""


def data_dir() -> Path:
    return Path(os.environ.get("COMADRE_DATA") or Path.home() / ".local" / "share" / "comadre")


def config_path() -> Path:
    return Path(os.environ.get("COMADRE_CONFIG") or REPO_ROOT / "config.toml")


def secrets_path() -> Path:
    return Path(os.environ.get("COMADRE_SECRETS") or data_dir() / "secrets.env")


def hermes_root() -> Path:
    root = os.environ.get("COMADRE_HERMES_ROOT") or os.environ.get("HERMES_HOME")
    return Path(root) if root else Path.home() / ".hermes"


def bridge_url() -> str:
    return (os.environ.get("COMADRE_BRIDGE") or DEFAULT_BRIDGE).rstrip("/")


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def load_secrets(path: Path | None = None) -> dict[str, str]:
    path = path or secrets_path()
    return parse_env_file(path) if path.exists() else {}


def update_secrets(values: dict[str, str], *, remove: tuple[str, ...] = (), path: Path | None = None) -> bool:
    """Atomically sets or removes keys in the secrets file (mode 600); never prints a value."""
    path = path or secrets_path()
    original = path.read_text(encoding="utf-8") if path.exists() else ""
    removed = set(remove) - set(values)
    seen: set[str] = set()
    lines: list[str] = []
    for line in original.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in removed:
            continue
        if key in values:
            if key not in seen:
                lines.append(f"{key}={values[key]}")
                seen.add(key)
            continue
        lines.append(line)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    text = "\n".join(lines).rstrip("\n") + "\n"
    if text == original:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return True


def normalize_phone(text: str, country: str = "593") -> str:
    """«099 123 4567» → «593991234567»; «+57 300…» keeps its code."""
    digits = re.sub(r"[^\d+]", "", text or "")
    if digits.startswith("+"):
        digits = digits[1:]
    elif digits.startswith("0"):
        digits = country + digits[1:]
    if not re.fullmatch(r"\d{8,15}", digits):
        raise ConfigError(f"«{text}» no es un número de WhatsApp (09… o con código de país).")
    return digits


@dataclass(frozen=True)
class Slot:
    """A daily time, or a weekly one when `weekday` is set."""
    at: time
    weekday: int | None = None

    @classmethod
    def parse(cls, text: str) -> "Slot":
        parts = text.strip().lower().split()
        weekday = WEEKDAYS[parts.pop(0)[:3]] if len(parts) == 2 else None
        hour, minute = (int(x) for x in parts[0].split(":"))
        return cls(time(hour, minute), weekday)


@dataclass
class Config:
    raw: dict
    tz: ZoneInfo
    name: str
    country: str
    tasks: list[str]
    days: list[int]
    lunch_hours: float
    gas_days: int
    per_caregiver: int
    seller_commission: float
    leader_commission: float
    floors: dict[str, float]
    crops: list[str]
    schedule: dict[str, Slot] = field(default_factory=dict)


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"No encuentro {path}.") from exc
    community, kitchen = raw.get("community", {}), raw.get("kitchen", {})
    daycare, harvest = raw.get("daycare", {}), raw.get("harvest", {})
    return Config(
        raw=raw,
        tz=ZoneInfo(community.get("timezone", "America/Guayaquil")),
        name=community.get("name", "Fogón Común"),
        country=str(community.get("country_code", "593")),
        tasks=list(kitchen.get("tasks", ["leña", "agua", "ollas"])),
        days=[int(d) for d in kitchen.get("days", [1, 2, 3, 4, 5, 6])],
        lunch_hours=float(kitchen.get("lunch_hours_saved", 1.5)),
        gas_days=int(kitchen.get("gas_cylinder_days", 6)),
        per_caregiver=int(daycare.get("children_per_caregiver", 8)),
        seller_commission=float(harvest.get("seller_commission_per_qq", 1.0)),
        leader_commission=float(harvest.get("leader_commission_per_qq", 0.25)),
        floors={k: float(v) for k, v in (harvest.get("floor_price") or {}).items()},
        crops=list(harvest.get("crops", ["cacao", "maíz"])),
        schedule={k: Slot.parse(v) for k, v in (raw.get("schedule") or {}).items()},
    )


def now(cfg: Config) -> datetime:
    """The community's wall clock, naive (every date in the database is local)."""
    fake = os.environ.get("COMADRE_NOW")
    if fake:
        return datetime.fromisoformat(fake).replace(tzinfo=None)
    return datetime.now(cfg.tz).replace(tzinfo=None, microsecond=0)
