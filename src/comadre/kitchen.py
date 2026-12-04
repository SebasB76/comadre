"""The Fogón Común: the men's shifts (firewood, water, pots), lunch headcounts, contributions, gas and the paid
workers' days.

A shift goes through: scheduled → the man confirms the evening before (or declines) → if nobody confirmed by the
morning check, the other men are asked to cover → the cook marks who actually showed up (done), and once she has
marked someone, the rest of that day's shifts are missed. A shift nobody verified stays as it was, never missed.
"""

from __future__ import annotations

from datetime import date, timedelta

from comadre import people
from comadre.app import App, day_name, short_date
from comadre.config import ConfigError

EMOJI = {"leña": "🪵", "agua": "💧", "ollas": "🍲"}
PENDING = ("scheduled", "declined")
COVER_ASKED = 4  # the men with the fewest shifts lately, not everyone
LUNCH_OPTIONS = [("1", 1), ("2", 2), ("3", 3), ("4", 4), ("5", 5), ("6", 6), ("7 o más", 7), ("Hoy no", 0)]


def label(task: str) -> str:
    return f"{task} {EMOJI.get(task, '')}".strip()


def cooking_days(app: App, start: date, count: int) -> list[date]:
    days, day = [], start
    while len(days) < count:
        if day.isoweekday() in app.cfg.days:
            days.append(day)
        day += timedelta(days=1)
    return days


def plan(app: App, start: date, days: int = 7, actor_id: int | None = None) -> int:
    """Fills the shifts of the next `days` cooking days that have none, giving each task to the man with the fewest
    shifts in the last four weeks who has none that day. Returns how many it created."""
    men = people.active(app.store, people.MAN)
    if not men:
        return 0
    created = 0
    for day in cooking_days(app, start, days):
        taken = {r["person_id"] for r in app.store.all("SELECT person_id FROM shifts WHERE day = ?", day.isoformat())}
        for task in app.cfg.tasks:
            if app.store.one("SELECT 1 FROM shifts WHERE day = ? AND task = ?", day.isoformat(), task):
                continue
            since = (day - timedelta(days=28)).isoformat()
            load = {r["person_id"]: r["n"] for r in app.store.all(
                "SELECT person_id, COUNT(*) n FROM shifts WHERE day >= ? GROUP BY person_id", since)}
            free = [m for m in men if m["id"] not in taken] or men
            chosen = min(free, key=lambda m: (load.get(m["id"], 0), m["id"]))
            app.store.run("INSERT INTO shifts (day, task, person_id, updated_at) VALUES (?, ?, ?, ?)",
                          day.isoformat(), task, chosen["id"], app.now.isoformat(timespec="seconds"))
            taken.add(chosen["id"])
            created += 1
    if created:
        app.store.log(app.now, actor_id, "shifts.plan", start=start.isoformat(), created=created)
    return created


def shifts_on(app: App, day: date) -> list:
    return app.store.all("SELECT s.*, p.name, p.phone FROM shifts s JOIN people p ON p.id = s.person_id "
                         "WHERE s.day = ? ORDER BY s.task", day.isoformat())


def _set(app: App, shift_id: int, status: str, actor_id: int | None, **extra) -> None:
    app.store.run("UPDATE shifts SET status = ?, updated_at = ? WHERE id = ?",
                  status, app.now.isoformat(timespec="seconds"), shift_id)
    app.store.log(app.now, actor_id, f"shift.{status}", shift=shift_id, **extra)


def remind(app: App) -> int:
    """The evening before: each man with a shift tomorrow gets a poll to confirm it."""
    tomorrow = app.today + timedelta(days=1)
    if tomorrow.isoweekday() not in app.cfg.days:
        return 0
    plan(app, app.today + timedelta(days=1), 7)
    sent = 0
    for shift in shifts_on(app, tomorrow):
        if shift["status"] != "scheduled":
            continue
        person = people.get(app.store, shift["person_id"])
        app.msg.poll(person, f"{people.first_name(person)}, mañana {day_name(tomorrow)} te toca {label(shift['task'])} "
                             "en el fogón. ¿Confirmas?",
                     [("✅ Ahí estaré", f"shift:confirm:{shift['id']}"), ("❌ No puedo", f"shift:decline:{shift['id']}")],
                     kind="shift", voters=[person["id"]])
        sent += 1
    return sent


def _ask_cover(app: App, shift) -> None:
    on_duty = {r["person_id"] for r in app.store.all("SELECT person_id FROM shifts WHERE day = ?", shift["day"])}
    since = (date.fromisoformat(shift["day"]) - timedelta(days=28)).isoformat()
    load = {r["person_id"]: r["n"] for r in app.store.all(
        "SELECT person_id, COUNT(*) n FROM shifts WHERE day >= ? GROUP BY person_id", since)}
    others = sorted((m for m in people.active(app.store, people.MAN) if m["id"] not in on_duty),
                    key=lambda m: (load.get(m["id"], 0), m["id"]))[:COVER_ASKED]
    when = "hoy" if shift["day"] == app.today.isoformat() else f"el {short_date(date.fromisoformat(shift['day']))}"
    for man in others:
        app.msg.poll(man, f"Falta quien haga {label(shift['task'])} {when} en el fogón. ¿Puedes cubrir?",
                     [("🙋 Yo cubro", f"shift:cover:{shift['id']}"), ("No puedo", "noop")],
                     kind="cover", voters=[man["id"]])
    from comadre import community
    community.ask_cover(app, shift, when)
    lead = people.leader(app.store)
    if lead:
        said = "no puede hacer" if shift["status"] == "declined" else "no confirmó"
        asked = "Pregunté en el grupo" if community.active(app) else f"Les pregunté a {len(others)} socios"
        app.msg.text(lead, f"⚠️ {shift['name']} {said} {label(shift['task'])} {when}. {asked} quién cubre.")


def check(app: App) -> int:
    """The morning check: any shift today still unconfirmed goes out for cover."""
    pending = [s for s in shifts_on(app, app.today) if s["status"] in PENDING]
    for shift in pending:
        if app.store.fire_once("cover", str(shift["id"]), app.now):
            _ask_cover(app, shift)
    return len(pending)


def verify(app: App) -> int:
    """After lunch: the cooks mark who actually did their shift (one poll, several answers)."""
    shifts = [s for s in shifts_on(app, app.today) if s["status"] != "done"]
    cooks = people.active(app.store, people.COOK)
    if not shifts or not cooks:
        return 0
    options = [(f"{label(s['task'])}: {s['name']}", f"shift:done:{s['id']}") for s in shifts]
    for cook in cooks:
        app.msg.poll(cook, "¿Quién cumplió hoy su turno en el fogón? Marca a todos los que vinieron.", options,
                     kind="verify", voters=[c["id"] for c in cooks], multi=True)
    return len(shifts)


def close_day(app: App, day: date) -> int:
    """Once the cook marked someone on `day`, whoever she did not mark missed their shift."""
    shifts = shifts_on(app, day)
    if not any(s["status"] == "done" for s in shifts):
        return 0
    missed = [s for s in shifts if s["status"] != "done" and s["status"] != "missed"]
    for shift in missed:
        _set(app, shift["id"], "missed", None, person=shift["person_id"])
    return len(missed)


def on_vote(app: App, action: list[str], voter) -> str | None:
    verb, shift_id = action[0], int(action[1])
    shift = app.store.one("SELECT s.*, p.name FROM shifts s JOIN people p ON p.id = s.person_id WHERE s.id = ?",
                          shift_id)
    if shift is None:
        return None
    what = f"{label(shift['task'])} del {short_date(date.fromisoformat(shift['day']))}"
    if verb == "confirm":
        _set(app, shift_id, "confirmed", voter["id"])
        return f"Gracias, {people.first_name(voter)}. Anotado: {what}."
    if verb == "decline":
        _set(app, shift_id, "declined", voter["id"])
        _ask_cover(app, app.store.one("SELECT s.*, p.name FROM shifts s JOIN people p ON p.id = s.person_id "
                                      "WHERE s.id = ?", shift_id))
        return f"Entendido. Busco quién cubra {what} y le aviso a la lideresa."
    if verb == "cover":
        if shift["status"] not in PENDING:
            return f"Gracias igual: {what} ya lo cubrió {shift['name']}."
        app.store.run("UPDATE shifts SET person_id = ?, original_id = COALESCE(original_id, ?), status = 'confirmed', "
                      "updated_at = ? WHERE id = ?", voter["id"], shift["person_id"],
                      app.now.isoformat(timespec="seconds"), shift_id)
        app.store.log(app.now, voter["id"], "shift.cover", shift=shift_id, original=shift["person_id"])
        lead = people.leader(app.store)
        if lead:
            app.msg.text(lead, f"🙋 {voter['name']} cubre {what} (le tocaba a {shift['name']}).")
        from comadre import community
        community.covered(app, voter, what)
        return f"¡Gracias, {people.first_name(voter)}! {what} queda a tu nombre."
    if verb == "done":
        if shift["status"] != "done":
            _set(app, shift_id, "done", voter["id"], person=shift["person_id"])
            app.store.run("INSERT OR IGNORE INTO workdays (day, person_id) VALUES (?, ?)", shift["day"], voter["id"])
        return None
    return None


def set_status(app: App, actor_id: int, day: date, task: str, status: str, person_name: str = "") -> str:
    """The leader's correction, by voice: «el martes Pedro sí llevó el agua»."""
    statuses = {"cumplió": "done", "cumplio": "done", "hecho": "done", "faltó": "missed", "falto": "missed",
                "confirmado": "confirmed", "pendiente": "scheduled"}
    status = statuses.get(people.plain(status), status)
    if status not in ("done", "missed", "confirmed", "scheduled"):
        raise ConfigError("El estado es cumplió, faltó, confirmado o pendiente.")
    shift = app.store.one("SELECT * FROM shifts WHERE day = ? AND task = ?", day.isoformat(), task)
    if shift is None:
        raise ConfigError(f"No hay turno de {task} el {short_date(day)}.")
    if person_name:
        person = people.find(app.store, person_name)
        if person["id"] != shift["person_id"]:
            app.store.run("UPDATE shifts SET person_id = ?, original_id = COALESCE(original_id, ?) WHERE id = ?",
                          person["id"], shift["person_id"], shift["id"])
    _set(app, shift["id"], status, actor_id, corrected=True)
    return f"Corregido: {label(task)} del {short_date(day)} → {status}."


def lunch_poll(app: App) -> int:
    """Each family's woman: how many eat at the fogón today."""
    if app.today.isoweekday() not in app.cfg.days:
        return 0
    sent, seen = 0, set()
    for woman in people.active(app.store, people.WOMAN):
        if not woman["family_id"] or woman["family_id"] in seen:
            continue
        seen.add(woman["family_id"])
        day = app.today.isoformat()
        app.msg.poll(woman, f"Buenos días, {people.first_name(woman)} 🌞 ¿Cuántos almuerzan hoy en el fogón de tu casa?",
                     [(text, f"lunch:{day}:{woman['family_id']}:{n}") for text, n in LUNCH_OPTIONS],
                     kind="lunch", voters=[w["id"] for w in people.women_of(app.store, woman["family_id"])])
        sent += 1
    return sent


def lunch_count(app: App) -> str:
    day = app.today.isoformat()
    row = app.store.one("SELECT COALESCE(SUM(portions), 0) n, COUNT(*) f FROM lunches WHERE day = ? AND portions > 0",
                        day)
    text = f"🍲 Hoy son {row['n']} almuerzos ({row['f']} familias)."
    for cook in people.active(app.store, people.COOK):
        app.msg.text(cook, text)
    return text


def on_lunch(app: App, action: list[str], voter) -> str:
    day, family_id, portions = action[0], int(action[1]), int(action[2])
    app.store.run("INSERT INTO lunches (day, family_id, portions) VALUES (?, ?, ?) "
                  "ON CONFLICT(day, family_id) DO UPDATE SET portions = excluded.portions", day, family_id, portions)
    app.store.log(app.now, voter["id"], "lunch", day=day, family=family_id, portions=portions)
    return "Anotado, hoy no almuerzan en el fogón." if portions == 0 else f"Anotado: {portions} 🍲. ¡Buen provecho!"


def contribution(app: App, actor_id: int, family_name: str, kind: str, description: str, amount: float) -> str:
    kind = "cuota" if people.plain(kind).startswith("cuota") or amount and not description else "especie"
    fam = people.family(app.store, family_name)
    app.store.run("INSERT INTO contributions (day, family_id, kind, description, amount) VALUES (?, ?, ?, ?, ?)",
                  app.today.isoformat(), fam, kind, description, amount)
    app.store.log(app.now, actor_id, "contribution", family=fam, kind=kind, description=description, amount=amount)
    return f"Aporte anotado: familia {people.family_name(app.store, fam)}, {kind}" + \
        (f" de ${amount:.2f}" if amount else "") + (f" ({description})" if description else "") + "."


def new_gas(app: App, actor_id: int) -> str:
    app.store.run("INSERT INTO gas (day) VALUES (?)", app.today.isoformat())
    app.store.log(app.now, actor_id, "gas.new")
    return f"Cilindro nuevo anotado. Calculo que dura hasta el {short_date(gas_runs_out(app))}."


def gas_runs_out(app: App) -> date:
    days = [date.fromisoformat(r["day"]) for r in app.store.all("SELECT day FROM gas ORDER BY day")]
    gaps = [(b - a).days for a, b in zip(days, days[1:]) if (b - a).days > 0]
    lasts = round(sum(gaps) / len(gaps)) if gaps else app.cfg.gas_days
    return (days[-1] if days else app.today) + timedelta(days=lasts)


def gas_check(app: App) -> bool:
    if not app.store.one("SELECT 1 FROM gas"):
        return False
    ends = gas_runs_out(app)
    if (ends - app.today).days > 1 or not app.store.fire_once("gas", ends.isoformat(), app.now):
        return False
    lead = people.leader(app.store)
    if lead:
        app.msg.text(lead, f"🔥 El gas se acabaría el {short_date(ends)}. ¿Quién compra el próximo cilindro?")
    return True


def workday(app: App, actor_id: int, person_name: str, day: date) -> str:
    person = people.find(app.store, person_name)
    app.store.run("INSERT OR IGNORE INTO workdays (day, person_id) VALUES (?, ?)", day.isoformat(), person["id"])
    app.store.log(app.now, actor_id, "workday", person=person["id"], day=day.isoformat())
    return f"Anotado: {person['name']} trabajó el {short_date(day)}."


def week_view(app: App, start: date) -> list[dict]:
    rows = app.store.all("SELECT s.*, p.name, o.name original FROM shifts s JOIN people p ON p.id = s.person_id "
                         "LEFT JOIN people o ON o.id = s.original_id WHERE s.day BETWEEN ? AND ? ORDER BY s.day, s.task",
                         start.isoformat(), (start + timedelta(days=6)).isoformat())
    return [dict(r) for r in rows]


def own_shift(app: App, person, day: date | None = None):
    """The person's next pending or confirmed shift (on `day` if given): what «no puedo ir» refers to."""
    query = "SELECT s.*, p.name FROM shifts s JOIN people p ON p.id = s.person_id WHERE s.person_id = ? AND s.day >= ? " \
            "AND s.status IN ('scheduled', 'confirmed')"
    args = [person["id"], app.today.isoformat()]
    if day:
        query += " AND s.day = ?"
        args.append(day.isoformat())
    return app.store.one(query + " ORDER BY s.day LIMIT 1", *args)


def cant_make(app: App, person, day: date | None = None) -> str:
    """«No puedo ir»: every shift of theirs that day goes out for cover."""
    first = own_shift(app, person, day)
    if first is None:
        return "No tienes un turno pendiente" + (f" el {short_date(day)}." if day else ".")
    done = " ".join(on_vote(app, ["decline", str(s["id"])], person) or "" for s in shifts_on(app, date.fromisoformat(first["day"]))
                    if s["person_id"] == person["id"] and s["status"] in ("scheduled", "confirmed"))
    from comadre import community
    return done + (" Ya pregunté en el grupo quién cubre: no lo repitas." if community.active(app) else "")


def volunteer(app: App, person, day: date, task: str = "") -> str:
    shifts = [s for s in shifts_on(app, day) if (not task or s["task"] == task) and (
        s["status"] == "declined" or (s["status"] == "scheduled" and s["day"] == app.today.isoformat()))]
    if not shifts:
        return f"El {short_date(day)} no falta nadie" + (f" para {task}." if task else ".")
    return on_vote(app, ["cover", str(shifts[0]["id"])], person) or ""
