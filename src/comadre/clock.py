"""What Comadre does on its own, at the times in config.toml [schedule], without the model.

`comadre reloj --servicio` (the s6 service comadre-reloj) checks every 20 s; each job runs once per slot (the
`fired` table), so a restart or a pass that ran late never sends twice, and a slot missed while the container was
down runs as soon as it is back, the same day.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta

from comadre import assembly, community, daycare, harvest, kitchen, scout
from comadre.app import App
from comadre.whatsapp import SendError

log = logging.getLogger(__name__)
TICK = 20
KITCHEN_DAYS_ONLY = {"daycare_arrivals", "lunch_poll", "lunch_count", "shift_check", "daycare_close", "shift_verify"}


def _close_and_remind(app: App) -> None:
    kitchen.close_day(app, app.today)
    kitchen.remind(app)


JOBS = {
    "daycare_arrivals": daycare.arrivals_poll,
    "lunch_poll": kitchen.lunch_poll,
    "lunch_count": kitchen.lunch_count,
    "agreements": lambda app: (assembly.remind_agreements(app), harvest.remind_unanswered(app), kitchen.gas_check(app)),
    "shift_check": kitchen.check,
    "daycare_close": daycare.close,
    "shift_verify": kitchen.verify,
    "shift_reminder": _close_and_remind,
    "leader_preview": assembly.preview,
    "assembly": assembly.send,
    "group_morning": community.morning,
    "group_evening": community.evening,
    "scout": scout.run,
}


def due(app: App, at: datetime) -> list[str]:
    """The jobs whose slot today has come and that have not run for it yet."""
    jobs = []
    for name, slot in app.cfg.schedule.items():
        if name not in JOBS or (slot.weekday and slot.weekday != at.isoweekday()):
            continue
        if name in KITCHEN_DAYS_ONLY and at.isoweekday() not in app.cfg.days:
            continue
        if at.time() >= slot.at:
            jobs.append(name)
    return sorted(jobs, key=lambda n: app.cfg.schedule[n].at)


def tick(app: App) -> list[str]:
    ran = []
    at = app.now
    for name in due(app, at):
        if not app.store.fire_once(name, at.date().isoformat(), at):
            continue
        try:
            JOBS[name](app)
            ran.append(name)
        except SendError as exc:  # WhatsApp is down: the job counts as done, its loss shows in the log
            log.error("%s: %s", name, exc)
        except Exception:
            log.exception("%s falló", name)
    try:
        from comadre import demo
        demo.autopilot(app)
    except Exception:
        log.exception("la demo no respondió sus encuestas")
    return ran


def serve() -> None:
    log.info("reloj de Comadre encendido")
    while True:
        try:
            with App.open() as app:
                ran = tick(app)
            if ran:
                log.info("corrió: %s", ", ".join(ran))
        except Exception:
            log.exception("vuelta del reloj")
        time.sleep(TICK)


def first_run_marks(app: App) -> None:
    """On a fresh install, today's past slots are marked done: the first boot at 15:00 must not send the morning."""
    if app.store.setting("clock_started"):
        return
    at = app.now
    for name in due(app, at):
        app.store.fire_once(name, at.date().isoformat(), at)
    app.store.set_setting("clock_started", at.isoformat(timespec="seconds"))


def run_day(app: App, until: datetime) -> list[str]:
    """`comadre simular`: steps the fake clock to each slot until `until`, running what falls due."""
    ran = []
    current = app.now
    while current <= until:
        slots = sorted({datetime.combine(current.date(), s.at) for s in app.cfg.schedule.values()
                        if datetime.combine(current.date(), s.at) >= current})
        for slot in slots:
            if slot > until:
                break
            os.environ["COMADRE_NOW"] = slot.isoformat()
            ran += [f"{slot:%a %H:%M} {name}" for name in tick(app)]
        current = datetime.combine(current.date() + timedelta(days=1), datetime.min.time())
        os.environ["COMADRE_NOW"] = current.isoformat()
    return ran
