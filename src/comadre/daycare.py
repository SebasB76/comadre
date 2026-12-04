"""The daycare next to the fogón: the caregiver marks each child in and out with polls, the mother hears both, and a
pickup by someone not on the child's list alerts the mother and the leader at once.

Each child's hours there are hours its mother got back: metrics.py counts them per family and day.
"""

from __future__ import annotations

from datetime import datetime

from comadre import people
from comadre.app import App, hhmm
from comadre.config import ConfigError
from comadre.whatsapp import MAX_OPTIONS

OTHER = "other"


def add_child(app: App, actor_id: int, name: str, family_name: str, pickups: list[str]) -> str:
    fam = people.family(app.store, family_name)
    child_id = app.store.run("INSERT INTO children (name, family_id) VALUES (?, ?)", name, fam)
    for pickup in pickups:
        add_pickup(app, actor_id, child_id, pickup)
    for mother in people.women_of(app.store, fam):
        app.store.run("INSERT INTO pickups (child_id, name, relation) VALUES (?, ?, 'mamá')", child_id, mother["name"])
    app.store.log(app.now, actor_id, "child.add", child=child_id, name=name, family=fam)
    return f"{name} (familia {people.family_name(app.store, fam)}) está en la lista de la guardería."


def add_pickup(app: App, actor_id: int, child_id: int, text: str) -> None:
    """«Carmen, abuela» → name and relation."""
    name, _, relation = text.partition(",")
    app.store.run("INSERT INTO pickups (child_id, name, relation) VALUES (?, ?, ?)", child_id, name.strip(),
                  relation.strip())
    app.store.log(app.now, actor_id, "pickup.add", child=child_id, name=name.strip(), relation=relation.strip())


def find_child(app: App, name: str):
    children = app.store.all("SELECT c.*, f.name family FROM children c JOIN families f ON f.id = c.family_id "
                             "WHERE c.active = 1")
    wanted = people.plain(name)
    matches = [c for c in children if people.plain(c["name"]) == wanted] or \
        [c for c in children if all(any(w2.startswith(w) for w2 in people.plain(f"{c['name']} {c['family']}").split())
                                    for w in wanted.split())]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ConfigError(f"No hay ningún niño «{name}» en la guardería.")
    raise ConfigError(f"«{name}» puede ser {', '.join(_caption(c) for c in matches)}.")


def present(app: App) -> list:
    return app.store.all("SELECT a.*, c.name, c.family_id, f.name family FROM attendance a "
                         "JOIN children c ON c.id = a.child_id JOIN families f ON f.id = c.family_id "
                         "WHERE a.day = ? AND a.left_at IS NULL ORDER BY a.arrived", app.today.isoformat())


def _caption(child) -> str:
    return f"{child['name']} ({child['family']})"


def _caregivers(app: App) -> list:
    return people.active(app.store, people.CAREGIVER)


def arrivals_poll(app: App) -> int:
    """The caregiver's list of children not yet in today, as polls of up to 12 she can tick several at once."""
    arrived = {r["child_id"] for r in app.store.all("SELECT child_id FROM attendance WHERE day = ?",
                                                     app.today.isoformat())}
    children = [c for c in app.store.all("SELECT c.*, f.name family FROM children c JOIN families f "
                                         "ON f.id = c.family_id WHERE c.active = 1 ORDER BY c.name")
                if c["id"] not in arrived]
    caregivers = _caregivers(app)
    if not children or not caregivers:
        return 0
    chunks = [children[i:i + MAX_OPTIONS] for i in range(0, len(children), MAX_OPTIONS)]
    for n, chunk in enumerate(chunks, 1):
        part = f" ({n}/{len(chunks)})" if len(chunks) > 1 else ""
        for caregiver in caregivers:
            app.msg.poll(caregiver, f"🧸 ¿Quién llegó a la guardería?{part} Marca a cada niño cuando entre.",
                         [(_caption(c), f"child:in:{c['id']}") for c in chunk],
                         kind="arrivals", voters=[c["id"] for c in caregivers], multi=True)
    return len(children)


def departures_poll(app: App) -> int:
    here = present(app)
    caregivers = _caregivers(app)
    if not here or not caregivers:
        return 0
    for start in range(0, len(here), MAX_OPTIONS):
        for caregiver in caregivers:
            app.msg.poll(caregiver, "👋 ¿Quién se va? Marca al niño cuando lo recojan.",
                         [(_caption(a), f"child:out:{a['child_id']}") for a in here[start:start + MAX_OPTIONS]],
                         kind="departures", voters=[c["id"] for c in caregivers], multi=True)
    return len(here)


def check_in(app: App, actor_id: int | None, child_id: int, at: datetime | None = None) -> str:
    at = at or app.now
    child = app.store.one("SELECT c.*, f.name family FROM children c JOIN families f ON f.id = c.family_id "
                          "WHERE c.id = ?", child_id)
    if app.store.one("SELECT 1 FROM attendance WHERE child_id = ? AND day = ?", child_id, at.date().isoformat()):
        return f"{child['name']} ya estaba anotado hoy."
    app.store.run("INSERT INTO attendance (child_id, day, arrived) VALUES (?, ?, ?)", child_id, at.date().isoformat(),
                  at.isoformat(timespec="seconds"))
    app.store.log(app.now, actor_id, "child.in", child=child_id)
    if actor_id:
        app.store.run("INSERT OR IGNORE INTO workdays (day, person_id) VALUES (?, ?)", at.date().isoformat(), actor_id)
    for mother in people.women_of(app.store, child["family_id"]):
        app.msg.text(mother, f"🧸 {child['name']} llegó a la guardería a las {hhmm(at)}.")
    _capacity(app)
    return f"{child['name']} entró a las {hhmm(at)}."


def _capacity(app: App) -> None:
    caregivers = max(1, len(_caregivers(app)))
    count = len(present(app))
    limit = app.cfg.per_caregiver * caregivers
    if count > limit and app.store.fire_once("capacity", app.today.isoformat(), app.now):
        lead = people.leader(app.store)
        text = (f"⚠️ Hay {count} niños en la guardería y el límite es {limit} "
                f"({app.cfg.per_caregiver} por cuidadora). Hace falta una ayudante.")
        for who in [lead, *_caregivers(app)]:
            if who:
                app.msg.text(who, text)


def check_out(app: App, actor_id: int | None, child_id: int) -> str:
    """Marks the child as leaving and asks the caregiver who takes them (the child's list, or someone else)."""
    visit = app.store.one("SELECT * FROM attendance WHERE child_id = ? AND day = ?", child_id, app.today.isoformat())
    child = app.store.one("SELECT * FROM children WHERE id = ?", child_id)
    if visit is None:
        return f"{child['name']} no tiene entrada hoy."
    if visit["left_at"]:
        return f"{child['name']} ya salió a las {hhmm(visit['left_at'])}."
    app.store.run("UPDATE attendance SET left_at = ? WHERE id = ?", app.now.isoformat(timespec="seconds"), visit["id"])
    app.store.log(app.now, actor_id, "child.out", child=child_id)
    pickups = app.store.all("SELECT * FROM pickups WHERE child_id = ? ORDER BY id", child_id)
    options = [(f"{p['name']}" + (f" ({p['relation']})" if p["relation"] else ""), f"pick:{visit['id']}:{p['id']}")
               for p in pickups[:MAX_OPTIONS - 1]] + [("Otra persona", f"pick:{visit['id']}:{OTHER}")]
    caregivers = _caregivers(app)
    caregiver = people.get(app.store, actor_id) if actor_id else None
    to = caregiver if caregiver and people.has(caregiver, people.CAREGIVER) else (caregivers[0] if caregivers else None)
    if to:
        app.msg.poll(to, f"{child['name']} se va con:", options, kind="pickup", voters=[c["id"] for c in caregivers])
    return f"{child['name']} sale a las {hhmm(app.now)}."


def picked(app: App, actor_id: int | None, visit_id: int, pickup: str, who_text: str = "") -> str:
    visit = app.store.one("SELECT a.*, c.name, c.family_id FROM attendance a JOIN children c ON c.id = a.child_id "
                          "WHERE a.id = ?", visit_id)
    if visit is None:
        return ""
    row = app.store.one("SELECT * FROM pickups WHERE id = ?", int(pickup)) if pickup != OTHER else None
    authorized = row is not None
    who = (f"{row['name']}" + (f" ({row['relation']})" if row["relation"] else "")) if row else (who_text or "otra persona")
    app.store.run("UPDATE attendance SET picked_by = ?, authorized = ? WHERE id = ?", who, int(authorized), visit_id)
    app.store.log(app.now, actor_id, "child.pickup", visit=visit_id, who=who, authorized=authorized)
    mothers = people.women_of(app.store, visit["family_id"])
    if authorized:
        for mother in mothers:
            app.msg.text(mother, f"👋 {visit['name']} salió de la guardería a las {hhmm(visit['left_at'])} con {who}.")
        return f"Listo: {visit['name']} se fue con {who}."
    alert = (f"⚠️ {visit['name']} salió de la guardería a las {hhmm(visit['left_at'])} con {who}, que no está en su "
             "lista de quién puede recogerlo. Llama a la cuidadora.")
    for who_to in [*mothers, people.leader(app.store)]:
        if who_to:
            app.msg.text(who_to, alert)
    return f"Anotado. Le avisé a la mamá de {visit['name']} y a la lideresa porque no está en su lista."


def pickup_by_name(app: App, actor_id: int, child_name: str, who: str) -> str:
    """By voice: «Sofía se fue con su abuela Carmen». Matched against the child's list."""
    child = find_child(app, child_name)
    visit = app.store.one("SELECT * FROM attendance WHERE child_id = ? AND day = ?", child["id"], app.today.isoformat())
    if visit is None:
        raise ConfigError(f"{child['name']} no tiene entrada hoy.")
    if not visit["left_at"]:
        app.store.run("UPDATE attendance SET left_at = ? WHERE id = ?", app.now.isoformat(timespec="seconds"),
                      visit["id"])
    said = set(people.plain(who).split())
    match = next((p for p in app.store.all("SELECT * FROM pickups WHERE child_id = ?", child["id"])
                  if set(people.plain(p["name"]).split()) & said), None)
    return picked(app, actor_id, visit["id"], str(match["id"]) if match else OTHER, who)


def on_vote(app: App, action: list[str], voter) -> str | None:
    if action[0] == "in":
        return check_in(app, voter["id"], int(action[1]))
    if action[0] == "out":
        return check_out(app, voter["id"], int(action[1]))
    return None


def on_pick(app: App, action: list[str], voter) -> str:
    return picked(app, voter["id"], int(action[0]), action[1])


def note(app: App, actor_id: int, child_name: str, text: str) -> str:
    child = find_child(app, child_name)
    app.store.run("INSERT INTO child_notes (child_id, at, text, by_id) VALUES (?, ?, ?, ?)", child["id"],
                  app.now.isoformat(timespec="seconds"), text, actor_id)
    app.store.log(app.now, actor_id, "child.note", child=child["id"])
    for mother in people.women_of(app.store, child["family_id"]):
        app.msg.text(mother, f"📝 Nota de la guardería sobre {child['name']}: {text}")
    return f"Nota guardada y enviada a la mamá de {child['name']}."


def close(app: App) -> list[str]:
    """At closing time: whoever is still in, to the caregiver and the leader."""
    still = present(app)
    if not still:
        return []
    names = [a["name"] for a in still]
    text = f"⏰ Siguen en la guardería: {', '.join(names)}. ¿Ya los recogieron?"
    for who in [*_caregivers(app), people.leader(app.store)]:
        if who:
            app.msg.text(who, text)
    return names


def today_view(app: App) -> list[dict]:
    rows = app.store.all("SELECT c.id, c.name, f.name family, a.arrived, a.left_at, a.picked_by, a.authorized "
                         "FROM children c JOIN families f ON f.id = c.family_id LEFT JOIN attendance a "
                         "ON a.child_id = c.id AND a.day = ? WHERE c.active = 1 ORDER BY c.name", app.today.isoformat())
    return [dict(r) for r in rows]
