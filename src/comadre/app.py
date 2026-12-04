"""What every part of Comadre works with: the database, the settings, the messenger and the clock."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from comadre.config import DAY_NAMES, Config, load_config, now
from comadre.db import Store
from comadre.whatsapp import Messenger


@dataclass
class App:
    store: Store
    cfg: Config
    msg: Messenger

    @classmethod
    def open(cls) -> "App":
        cfg = load_config()
        store = Store()
        return cls(store, cfg, Messenger(store, cfg))

    @property
    def now(self) -> datetime:
        return now(self.cfg)

    @property
    def today(self) -> date:
        return self.now.date()

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "App":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def day_name(day: date) -> str:
    return DAY_NAMES[day.isoweekday()]


def short_date(day: date) -> str:
    months = ["", "ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    return f"{day_name(day)} {day.day} {months[day.month]}"


def hhmm(at: datetime | str | None) -> str:
    if not at:
        return ""
    at = datetime.fromisoformat(at) if isinstance(at, str) else at
    return f"{at.hour}:{at.minute:02d}"


def money(amount: float) -> str:
    return f"${amount:,.2f}"


def qq(amount: float) -> str:
    return f"{amount:g} qq"
