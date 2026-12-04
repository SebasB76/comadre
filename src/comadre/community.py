"""Comadre as one more member of the community's WhatsApp group: what she posts there on her own.

Mornings, the day's shifts and events; evenings, thanks to whoever did their shift and what is coming tomorrow; a
shift nobody can do goes to the whole group as a poll, and the first man to tap takes it. The group never sees an
amount of money that belongs to one person: only totals and how many confirmed.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from comadre import kitchen, people
from comadre.app import App, day_name, hhmm, short_date


def active(app: App) -> bool:
    return bool(app.store.setting("group"))


def _events_on(app: App, day: date) -> list:
    return app.store.all("SELECT * FROM events WHERE cancelled = 0 AND substr(starts_at, 1, 10) = ? ORDER BY starts_at",
                         day.isoformat())


def _event_line(event) -> str:
    at = datetime.fromisoformat(event["starts_at"])
    place = f" en {event['place']}" if event["place"] else ""
    return f"📣 {event['title']}: {short_date(at.date())} a las {hhmm(at)}{place}."


def _shift_line(shifts) -> str:
    return " · ".join(f"{kitchen.label(s['task'])} {people.first_name(s)}" for s in shifts)


def morning(app: App) -> bool:
    if not active(app):
        return False
    lines = []
    if app.today.isoweekday() in app.cfg.days:
        kitchen.plan(app, app.today, 7)
        shifts = kitchen.shifts_on(app, app.today)
        cooks = [people.first_name(c) for c in people.active(app.store, people.COOK)]
        lines.append(f"🔥 Buenos días, {app.cfg.name}. Hoy {day_name(app.today)} en el fogón:")
        if shifts:
            lines.append(_shift_line(shifts))
        if cooks:
            lines.append(f"Cocinan {' y '.join(cooks)}. La guardería abre a las {hhmm_slot(app, 'daycare_arrivals')}.")
    lines += [_event_line(e) for e in _events_on(app, app.today)]
    due = app.store.all("SELECT a.*, p.name FROM agreements a LEFT JOIN people p ON p.id = a.owner_id "
                        "WHERE a.status = 'open' AND a.due = ?", app.today.isoformat())
    lines += [f"🤝 Hoy vence: {a['text']}" + (f" ({people.first_name(a)})" if a["name"] else "") for a in due]
    if not lines:
        return False
    app.msg.text("grupo", "\n".join(lines))
    return True


def hhmm_slot(app: App, name: str) -> str:
    slot = app.cfg.schedule.get(name)
    return slot.at.strftime("%-H:%M") if slot else ""


def evening(app: App) -> bool:
    if not active(app):
        return False
    today = app.today.isoformat()
    lines = []
    done = [s for s in kitchen.shifts_on(app, app.today) if s["status"] == "done"]
    if done:
        lines.append("✅ Hoy cumplieron su turno: " + ", ".join(
            f"{people.first_name(s)} ({s['task']})" for s in done) + ". ¡Gracias! 👏")
    lunches = app.store.one("SELECT COALESCE(SUM(portions), 0) n, COUNT(*) f FROM lunches WHERE day = ? AND portions > 0",
                            today)
    kids = app.store.one("SELECT COUNT(*) n FROM attendance WHERE day = ?", today)["n"]
    if lunches["n"] or kids:
        lines.append(f"🍲 Salieron {lunches['n']} almuerzos para {lunches['f']} familias"
                     + (f" y la guardería cuidó a {kids} niños." if kids else "."))
    paid = app.store.one("SELECT COUNT(DISTINCT owner_id) n, COALESCE(SUM(quintales), 0) q FROM sale_parts "
                         "WHERE status = 'paid' AND substr(answered_at, 1, 10) = ?", today)
    if paid["n"]:
        lines.append(f"🌱 {paid['n']} socia{'s' if paid['n'] > 1 else ''} confirmaron hoy que les llegó la plata de "
                     f"{paid['q']:g} qq vendidos a su nombre. 💪")
    tomorrow = app.today + timedelta(days=1)
    if tomorrow.isoweekday() in app.cfg.days:
        kitchen.plan(app, tomorrow, 7)
        shifts = kitchen.shifts_on(app, tomorrow)
        if shifts:
            lines.append(f"Mañana {day_name(tomorrow)}: {_shift_line(shifts)}")
    lines += [_event_line(e).replace("📣 ", "📣 Mañana: ", 1) for e in _events_on(app, tomorrow)]
    if not lines:
        return False
    app.msg.text("grupo", "\n".join(lines))
    from comadre import web
    url = web.link(app, None, "assembly")
    if url:
        app.msg.page("grupo", "📊 Cómo va el fogón esta semana: turnos, almuerzos, guardería y la cosecha a nombre de "
                              "ellas.", "Ver la semana", url)
    return True


def ask_cover(app: App, shift, when: str) -> None:
    if not active(app):
        return
    on_duty = {r["person_id"] for r in app.store.all("SELECT person_id FROM shifts WHERE day = ?", shift["day"])}
    men = [m["id"] for m in people.active(app.store, people.MAN) if m["id"] not in on_duty] or \
        [m["id"] for m in people.active(app.store, people.MAN) if m["id"] != shift["person_id"]]
    app.msg.poll("grupo", f"🙋 Falta quien haga {kitchen.label(shift['task'])} {when} en el fogón. ¿Quién cubre? "
                          "El primero que toque se queda con el turno.",
                 [("🙋 Yo cubro", f"shift:cover:{shift['id']}"), ("Esta vez no puedo", "noop")], kind="cover",
                 voters=men)


def covered(app: App, voter, what: str) -> None:
    if active(app):
        app.msg.text("grupo", f"🙋 {people.first_name(voter)} cubre {what}. ¡Gracias, {people.first_name(voter)}!")


def add_event(app: App, actor_id: int | None, title: str, starts_at: datetime, place: str = "") -> str:
    event_id = app.store.run("INSERT INTO events (title, starts_at, place, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
                             title.strip(), starts_at.isoformat(timespec="minutes"), place.strip(), actor_id,
                             app.now.isoformat(timespec="seconds"))
    app.store.log(app.now, actor_id, "event.add", event=event_id, title=title, starts_at=starts_at.isoformat())
    event = app.store.one("SELECT * FROM events WHERE id = ?", event_id)
    if active(app):
        app.msg.text("grupo", f"{_event_line(event)} Se los recuerdo el día antes y esa mañana.")
        return f"Evento #{event_id} anotado y ya anunciado en el grupo: no lo repitas (en el grupo contesta [silencio])."
    return f"Evento #{event_id} anotado: {title}, {short_date(starts_at.date())} a las {hhmm(starts_at)}."


def cancel_event(app: App, actor_id: int, event_id: int) -> str:
    event = app.store.one("SELECT * FROM events WHERE id = ? AND cancelled = 0", event_id)
    if event is None:
        return f"No encuentro el evento #{event_id}."
    app.store.run("UPDATE events SET cancelled = 1 WHERE id = ?", event_id)
    app.store.log(app.now, actor_id, "event.cancel", event=event_id)
    if active(app):
        app.msg.text("grupo", f"🚫 Se suspende: {event['title']} ({short_date(datetime.fromisoformat(event['starts_at']).date())}).")
    return f"Evento #{event_id} cancelado y avisado."


def upcoming(app: App, days: int = 30) -> list[dict]:
    rows = app.store.all("SELECT * FROM events WHERE cancelled = 0 AND starts_at >= ? AND starts_at < ? ORDER BY starts_at",
                         app.today.isoformat(), (app.today + timedelta(days=days)).isoformat())
    return [{"id": r["id"], "titulo": r["title"], "cuando": r["starts_at"], "lugar": r["place"]} for r in rows]
