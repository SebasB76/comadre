"""What the pilot has to show: hours each woman got back, taken from what Comadre already records (lunches eaten at
the fogón, hours her children spent in the daycare), next to the «24-hour clock» survey before and after.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from comadre import people, web
from comadre.app import App
from comadre.config import ConfigError

HOUR_OPTIONS = [("Menos de 1 hora", 0.5), ("1 a 2 horas", 1.5), ("2 a 3 horas", 2.5), ("3 a 4 horas", 3.5),
                ("Más de 4 horas", 4.5)]
QUESTIONS = {"cocina": "En un día normal, ¿cuántas horas te pasas cocinando?",
             "cuidado": "En un día normal, ¿cuántas horas te pasas cuidando a los niños?"}
PERIODS = ("antes", "despues")
ACTIVITIES = ("sleep", "cook", "care", "farm", "paid", "home", "community", "rest")
HOURS = 24


def week_of(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.isoweekday() - 1)
    return start, start + timedelta(days=6)


def recovered(app: App, start: date, end: date) -> dict:
    cooking = app.store.one("SELECT COUNT(*) n FROM lunches WHERE portions > 0 AND day BETWEEN ? AND ?",
                            start.isoformat(), end.isoformat())["n"] * app.cfg.lunch_hours
    care = 0.0
    spans: dict[tuple[int, str], list[datetime]] = {}
    for row in app.store.all("SELECT a.*, c.family_id FROM attendance a JOIN children c ON c.id = a.child_id "
                             "WHERE a.day BETWEEN ? AND ?", start.isoformat(), end.isoformat()):
        arrived = datetime.fromisoformat(row["arrived"])
        left = datetime.fromisoformat(row["left_at"]) if row["left_at"] else min(app.now, arrived.replace(hour=14))
        span = spans.setdefault((row["family_id"], row["day"]), [arrived, left])
        span[0], span[1] = min(span[0], arrived), max(span[1], left)
    for first, last in spans.values():
        care += max(0.0, (last - first).total_seconds() / 3600)
    women = len({w["family_id"] for w in people.active(app.store, people.WOMAN) if w["family_id"]}) or 1
    total = cooking + care
    return {"cocina": round(cooking, 1), "cuidado": round(care, 1), "total": round(total, 1),
            "por_mujer": round(total / women, 1), "familias": women}


def period_of(text: str) -> str:
    return "despues" if people.plain(text).startswith("desp") else "antes"


def survey_send(app: App, actor_id: int, period: str) -> int:
    """The two questions as polls to each woman, and to every member the link to paint their whole day."""
    period = period_of(period)
    app.store.set_setting("survey_period", period)
    for man in people.active(app.store, people.MAN):
        url = web.link(app, man, "clock")
        if url and not people.has(man, people.WOMAN):
            app.msg.page(man, "🕐 ¿En qué se te va el día? Pinta tus 24 horas: toca y listo.", "Pintar mi día", url)
    sent = 0
    for woman in people.active(app.store, people.WOMAN):
        url = web.link(app, woman, "clock")
        if url:
            app.msg.page(woman, "🕐 ¿En qué se te va el día? Pinta tus 24 horas: toca y listo. O contesta estas "
                                "dos preguntas.", "Pintar mi día", url)
        for key, question in QUESTIONS.items():
            app.msg.poll(woman, question, [(label, f"survey:{period}:{key}:{hours}") for label, hours in HOUR_OPTIONS],
                         kind="survey", voters=[woman["id"]])
        sent += 1
    app.store.log(app.now, actor_id, "survey.send", period=period, women=sent)
    return sent


def on_survey(app: App, action: list[str], voter) -> str:
    period, question, hours = action[0], action[1], float(action[2])
    app.store.run("INSERT INTO survey (person_id, period, question, hours, at) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT(person_id, period, question) DO UPDATE SET hours = excluded.hours, at = excluded.at",
                  voter["id"], period, question, hours, app.now.isoformat(timespec="seconds"))
    return "Gracias 🙏"


def survey_result(app: App) -> dict:
    out = {}
    for period in PERIODS:
        rows = app.store.all("SELECT question, AVG(hours) h, COUNT(*) n FROM survey WHERE period = ? GROUP BY question",
                             period)
        out[period] = {r["question"]: {"horas_al_dia": round(r["h"], 1), "respuestas": r["n"]} for r in rows}
        out[period]["reloj_24h"] = clock_result(app, period)
    return out


def is_man(person) -> bool:
    return people.has(person, people.MAN) and not people.has(person, people.WOMAN)


def clock_of(app: App, person_id: int, period: str) -> list[str]:
    row = app.store.one("SELECT hours FROM day_clock WHERE person_id = ? AND period = ?", person_id, period)
    return json.loads(row["hours"]) if row else [""] * HOURS


def clock_save(app: App, actor_id: int, person_id: int, period: str, hours: list[str]) -> str:
    """One person's «24-hour clock»: what they do each hour of a normal day, before the pilot or after it."""
    period = period_of(period)
    if len(hours) != HOURS or any(h and h not in ACTIVITIES for h in hours):
        raise ConfigError("El reloj tiene que tener las 24 horas.")
    if not any(hours):
        raise ConfigError("Pinta al menos una hora.")
    app.store.run("INSERT INTO day_clock (person_id, period, hours, at) VALUES (?, ?, ?, ?) ON CONFLICT(person_id, "
                  "period) DO UPDATE SET hours = excluded.hours, at = excluded.at", person_id, period,
                  json.dumps(hours), app.now.isoformat(timespec="seconds"))
    app.store.log(app.now, actor_id, "clock.save", person=person_id, period=period,
                  **{a: hours.count(a) for a in ACTIVITIES if a in hours})
    return f"{sum(1 for h in hours if h)} de 24 horas"


def clock_result(app: App, period: str) -> dict:
    """Average hours a day per activity, women apart from men."""
    groups: dict[str, list[list[str]]] = {"mujeres": [], "hombres": []}
    for row in app.store.all("SELECT d.hours, p.roles FROM day_clock d JOIN people p ON p.id = d.person_id "
                             "WHERE d.period = ?", period):
        groups["hombres" if is_man(row) else "mujeres"].append(json.loads(row["hours"]))
    return {group: {"personas": len(clocks),
                    "horas": {a: round(sum(c.count(a) for c in clocks) / len(clocks), 1) if clocks else 0.0
                              for a in ACTIVITIES}}
            for group, clocks in groups.items()}
