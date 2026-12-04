"""What the pilot has to show: hours each woman got back, taken from what Comadre already records (lunches eaten at
the fogón, hours her children spent in the daycare), next to the «24-hour clock» survey before and after.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from comadre import people
from comadre.app import App

HOUR_OPTIONS = [("Menos de 1 hora", 0.5), ("1 a 2 horas", 1.5), ("2 a 3 horas", 2.5), ("3 a 4 horas", 3.5),
                ("Más de 4 horas", 4.5)]
QUESTIONS = {"cocina": "En un día normal, ¿cuántas horas te pasas cocinando?",
             "cuidado": "En un día normal, ¿cuántas horas te pasas cuidando a los niños?"}
PERIODS = ("antes", "despues")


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


def survey_send(app: App, actor_id: int, period: str) -> int:
    period = "despues" if people.plain(period).startswith("desp") else "antes"
    sent = 0
    for woman in people.active(app.store, people.WOMAN):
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
    return out
