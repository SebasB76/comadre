"""A made-up community to show Comadre working: `comadre demo` seeds it, `comadre simular` lives its last days.

Everyone but the leader has a demo number (whatsapp.DEMO_PREFIX), which no phone has: what they would get lands in
the outbox, and the simulation answers their polls the way people do (most confirm, one declines and another covers,
one child leaves with someone off the list, one woman says her money did not arrive). No real person's data.
"""

from __future__ import annotations

import json
import logging
import os
import random
from datetime import datetime, time, timedelta

from comadre import assembly, clock, daycare, harvest, people, polls
from comadre.app import App
from comadre.whatsapp import DEMO_PREFIX, SendError

log = logging.getLogger(__name__)

SURNAMES = ["Vera", "Mora", "Bajaña", "Cedeño", "Zambrano", "Alvarado", "Chóez", "Franco", "Mendoza", "Quinto",
            "Villamar", "Briones", "Coello", "Macías", "Peñafiel", "Rugel", "Salazar", "Tomalá", "Ulloa", "Yagual",
            "Aguirre", "Bravo", "Carranza", "Durán", "Espinoza"]
WOMEN = ["María", "Rosa", "Carmen", "Juana", "Mercedes", "Gloria", "Patricia", "Narcisa", "Teresa", "Lucía", "Martha",
         "Blanca", "Elena", "Fátima", "Inés", "Leonor", "Marlene", "Norma", "Olga", "Piedad", "Ramona", "Silvia",
         "Tania", "Victoria", "Yolanda"]
MEN = ["Juan", "Pedro", "Luis", "José", "Carlos", "Manuel", "Jorge", "Ángel", "Segundo", "Ramón", "Víctor", "Héctor",
       "Wilson", "Fausto", "Galo", "Hugo", "Iván", "Julio", "Kléber", "Lenin", "Marcos", "Néstor", "Orlando",
       "Pablo", "Raúl"]
KIDS = ["Sofía", "Mateo", "Valentina", "Thiago", "Camila", "Santiago", "Isabella", "Emiliano", "Luciana", "Dylan",
        "Ariana", "Joel", "Danna", "Kevin", "Brithany", "Jair", "Ainhoa", "Sebastián", "Nayeli", "Josué"]


def demo_phone(n: int) -> str:
    return f"{DEMO_PREFIX}{n:05d}"


def seed(app: App, leader_phone: str, leader_name: str, leader_roles: list[str]) -> str:
    if len(people.active(app.store)) > 1:  # the leader alone is what each boot registers
        return "Ya hay una comunidad registrada: la demo no la toca."
    at = app.now
    leader = people.add(app.store, at, None, leader_name, leader_phone, leader_roles, "", app.cfg.country)
    n = 1
    for i, surname in enumerate(SURNAMES):
        if i:
            people.add(app.store, at, leader["id"], f"{WOMEN[i]} {surname}", demo_phone(n), [people.WOMAN], surname)
            n += 1
        people.add(app.store, at, leader["id"], f"{MEN[i]} {surname}", demo_phone(n), [people.MAN], surname)
        n += 1
    for i, name in enumerate(["Rosario Pincay", "Dolores Tumbaco"]):
        people.add(app.store, at, leader["id"], name, demo_phone(900 + i), [people.COOK])
    people.add(app.store, at, leader["id"], "Alexandra Quimí", demo_phone(910), [people.CAREGIVER])
    for i, kid in enumerate(KIDS):
        surname = SURNAMES[(i * 7 + 3) % len(SURNAMES)]
        grandma = f"{WOMEN[(i + 5) % len(WOMEN)]} {surname}, abuela"
        daycare.add_child(app, leader["id"], f"{kid} {surname}", surname, [grandma] if i % 3 == 0 else [])
    _set_cursor(app)
    return (f"Comunidad demo creada: {len(people.active(app.store))} personas, {len(KIDS)} niños. "
            f"La lideresa es {leader['name']} ({', '.join(leader_roles)}).")


def _answer(app: App, poll, rng: random.Random) -> list[tuple[str, list[str]]]:
    """Who votes what on one demo poll: [(voter phone, chosen labels)]."""
    options = list(json.loads(poll["options"]))
    voters = [people.get(app.store, v) for v in json.loads(poll["voters"])]
    voter = voters[0] if voters else None
    if voter is None or not str(voter["phone"]).startswith(DEMO_PREFIX):
        return []
    kind = poll["kind"]
    if kind == "shift":
        return [(voter["phone"], [options[0] if rng.random() < 0.85 else options[1]])]
    if kind == "cover":
        in_group = poll["chat"].endswith("@g.us")
        return [(voter["phone"], [options[0]])] if in_group or rng.random() < 0.3 else []
    if kind == "lunch":
        return [(voter["phone"], [rng.choice(options[1:6]) if rng.random() < 0.9 else options[-1]])]
    if kind == "verify":
        return [(voter["phone"], [o for o in options if rng.random() < 0.88])]
    if kind == "departures":
        return [(voter["phone"], options)]
    if kind == "arrivals":
        return [(voter["phone"], [o for o in options if rng.random() < 0.75])]
    if kind == "pickup":
        stranger = rng.random() < 0.04
        return [(voter["phone"], [options[-1] if stranger or len(options) == 1 else options[0]])]
    if kind in ("receipt", "agreement"):
        return [(voter["phone"], [options[0]])]
    if kind == "payment":
        return [(voter["phone"], [options[0] if rng.random() < 0.93 else options[1]])]
    if kind == "survey":
        return [(voter["phone"], [rng.choice(options[2:])])]
    return []


def _answer_polls(app: App, since: int, rng: random.Random) -> int:
    """Answers every demo poll sent after rowid `since`, and those its answers send in turn (a pickup)."""
    while rows := app.store.all("SELECT rowid, * FROM polls WHERE rowid > ? ORDER BY rowid", since):
        for poll in rows:
            for phone, labels in _answer(app, poll, rng):
                if not labels:
                    continue
                try:
                    polls.vote(app, poll["id"], labels, phone)
                except SendError as exc:  # a notice to a real person failed: the demo answer still counts
                    log.warning("demo %s: %s", poll["kind"], exc)
        since = rows[-1]["rowid"]
    return since


def _set_clock(at: datetime) -> None:
    os.environ["COMADRE_NOW"] = at.isoformat(timespec="seconds")


def simulate(app: App, days: int, seed_value: int = 7) -> list[str]:
    """Lives the last `days` days (ending yesterday) on a fake clock, all messages to the outbox."""
    rng = random.Random(seed_value)
    os.environ["COMADRE_SIMULATE"] = "1"
    tts = os.environ.get("COMADRE_TTS")
    os.environ["COMADRE_TTS"] = "off"
    real_now = os.environ.get("COMADRE_NOW")
    start = datetime.combine(app.today - timedelta(days=days), time(6, 0))
    leader = people.leader(app.store)
    women = people.active(app.store, people.WOMAN)
    men = people.active(app.store, people.MAN)
    caregiver = next(iter(people.active(app.store, people.CAREGIVER)), None)
    log: list[str] = []
    since = 0
    try:
        for offset in range(days):
            day = start.date() + timedelta(days=offset)
            slots = sorted({s.at for s in app.cfg.schedule.values()} | {time(11, 30), time(12, 45), time(16, 0)})
            for slot in slots:
                at = datetime.combine(day, slot)
                _set_clock(at)
                log += [f"{at:%a %H:%M} {name}" for name in clock.tick(app)]
                since = _answer_polls(app, since, rng)
                if slot == time(12, 45) and caregiver:
                    daycare.departures_poll(app)
                    since = _answer_polls(app, since, rng)
                if slot == time(16, 0) and day.isoweekday() in (2, 4):
                    for woman in rng.sample(women, 4):
                        harvest.delivery(app, leader["id"], woman["name"], "cacao", rng.choice([1, 1.5, 2, 3]),
                                         rng.choice(men)["name"])
                    since = _answer_polls(app, since, rng)
                if slot == time(16, 0) and day.isoweekday() == 5:
                    stock = sum(harvest.remaining(app, d["id"]) for d in app.store.all(
                        "SELECT id FROM deliveries WHERE crop = 'cacao'"))
                    if stock:
                        seller = rng.choice(men)
                        harvest.sale(app, seller["id"], seller["name"], "cacao", stock, 118.0, "Comercial del Río")
                        since = _answer_polls(app, since, rng)
                if slot == time(11, 30) and offset == 0:
                    assembly.add_agreement(app, leader["id"], "Arreglar el techo de la cocina", men[1]["name"],
                                           day + timedelta(days=3))
                    assembly.add_agreement(app, leader["id"], "Conseguir dos ollas grandes más", women[2]["name"],
                                           day + timedelta(days=5))
                    assembly.add_agreement(app, leader["id"], "Pintar el cuarto de la guardería", men[4]["name"],
                                           day + timedelta(days=12))
    finally:
        _set_cursor(app)
        os.environ.pop("COMADRE_SIMULATE", None)
        if tts is None:
            os.environ.pop("COMADRE_TTS", None)
        else:
            os.environ["COMADRE_TTS"] = tts
        if real_now:
            os.environ["COMADRE_NOW"] = real_now
        else:
            os.environ.pop("COMADRE_NOW", None)
    return log


def _set_cursor(app: App) -> None:
    last = app.store.one("SELECT COALESCE(MAX(rowid), 0) n FROM polls")["n"]
    app.store.set_setting("demo_cursor", str(last))


def _demo_people(app: App) -> list:
    return [p for p in app.store.all("SELECT * FROM people") if str(p["phone"] or "").startswith(DEMO_PREFIX)]


def autopilot(app: App) -> int:
    """Live, the demo people answer their polls as the simulation does, so the demo keeps going day after day: the
    clock calls this after each pass. A day's departures start at 12:45, as the caregiver would."""
    if os.environ.get("COMADRE_SIMULATE") or not app.store.setting("demo_cursor"):
        return 0
    cursor = int(app.store.setting("demo_cursor") or 0)
    answered = _answer_polls(app, cursor, random.Random())
    if (app.now.time() >= time(12, 45) and app.today.isoweekday() in app.cfg.days
            and app.store.fire_once("demo_departures", app.today.isoformat(), app.now)):
        daycare.departures_poll(app)
        answered = _answer_polls(app, answered, random.Random())
    app.store.set_setting("demo_cursor", str(answered))
    return answered - cursor


def wipe(app: App) -> str:
    """Removes the demo community before the real one starts: its people, families, children and everything they
    did. The audit log keeps its rows: it is never edited."""
    demo = [p["id"] for p in _demo_people(app)]
    if not demo:
        return "No hay comunidad demo."
    marks = ",".join("?" * len(demo))
    run = app.store.run
    run(f"UPDATE people SET family_id = NULL WHERE id NOT IN ({marks})", *demo)
    families = [r["id"] for r in app.store.all(
        f"SELECT f.id FROM families f WHERE NOT EXISTS (SELECT 1 FROM people p WHERE p.family_id = f.id "
        f"AND p.id NOT IN ({marks}))", *demo)]
    fam = ",".join("?" * len(families)) or "NULL"
    kids = [r["id"] for r in app.store.all(f"SELECT id FROM children WHERE family_id IN ({fam})", *families)]
    kid = ",".join("?" * len(kids)) or "NULL"
    sales = [r["id"] for r in app.store.all(f"SELECT DISTINCT sale_id id FROM sale_parts WHERE owner_id IN ({marks}) "
                                            f"UNION SELECT id FROM sales WHERE seller_id IN ({marks})", *demo, *demo)]
    sale = ",".join("?" * len(sales)) or "NULL"
    run(f"DELETE FROM sale_parts WHERE sale_id IN ({sale})", *sales)
    run(f"DELETE FROM sales WHERE id IN ({sale})", *sales)
    run(f"DELETE FROM deliveries WHERE owner_id IN ({marks})", *demo)
    for table in ("attendance", "child_notes", "pickups"):
        run(f"DELETE FROM {table} WHERE child_id IN ({kid})", *kids)
    run(f"DELETE FROM children WHERE id IN ({kid})", *kids)
    for table, column in (("shifts", "person_id"), ("workdays", "person_id"), ("survey", "person_id"),
                          ("agreements", "owner_id")):
        run(f"DELETE FROM {table} WHERE {column} IN ({marks})", *demo)
    run(f"DELETE FROM lunches WHERE family_id IN ({fam})", *families)
    run(f"DELETE FROM contributions WHERE family_id IN ({fam})", *families)
    run("DELETE FROM gas")
    run("DELETE FROM outbox")
    run(f"DELETE FROM people WHERE id IN ({marks})", *demo)
    run(f"DELETE FROM families WHERE id IN ({fam})", *families)
    run("DELETE FROM settings WHERE key = 'demo_cursor'")
    app.store.log(app.now, None, "demo.wipe", people=len(demo), children=len(kids))
    return f"Demo borrada: {len(demo)} personas y {len(kids)} niños. Queda lo real."
