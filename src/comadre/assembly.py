"""The Saturday assembly: the week's summary (the leader reviews it on Friday, the group gets it in text and voice on
Saturday) and the agreements, each with who answers for it and by when, followed up until they are done.
"""

from __future__ import annotations

from datetime import date, timedelta

from comadre import harvest, kitchen, metrics, people, voice, web
from comadre.app import App, day_name, money, qq, short_date
from comadre.config import ConfigError


def summary(app: App, day: date | None = None) -> str:
    start, _ = metrics.week_of(day or app.today)
    end = min(start + timedelta(days=6), day or app.today)
    s, e = start.isoformat(), end.isoformat()
    # Today's shifts count once the cook has marked them; until then the day is still going.
    shifts = [x for x in app.store.all("SELECT s.*, p.name FROM shifts s JOIN people p ON p.id = s.person_id "
                                       "WHERE s.day BETWEEN ? AND ? AND s.day <= ? ORDER BY s.day", s, e,
                                       app.today.isoformat())
              if x["day"] < app.today.isoformat() or x["status"] in ("done", "missed")]
    done = [x for x in shifts if x["status"] == "done"]
    missed = [x for x in shifts if x["status"] == "missed"]
    covered = [x for x in shifts if x["original_id"]]
    lines = [f"📋 *Resumen de la semana* ({short_date(start)} – {short_date(end)})", "", "🔥 *Fogón*",
             f"Turnos cumplidos: {len(done)} de {len(shifts)}"]
    if missed:
        lines.append("Faltaron: " + ", ".join(f"{x['task']} ({day_name(date.fromisoformat(x['day']))}, {x['name']})"
                                              for x in missed))
    if covered:
        lines.append(f"Cubrieron a un compañero: {', '.join(sorted({x['name'] for x in covered}))} 🙌")
    lunches = app.store.one("SELECT COALESCE(SUM(portions), 0) n FROM lunches WHERE day BETWEEN ? AND ?", s, e)["n"]
    lines.append(f"Almuerzos servidos: {lunches}")
    fees = app.store.one("SELECT COALESCE(SUM(amount), 0) a, COUNT(*) n FROM contributions WHERE day BETWEEN ? AND ?",
                         s, e)
    if fees["n"]:
        lines.append(f"Aportes: {fees['n']} ({money(fees['a'])} en efectivo)")

    visits = app.store.all("SELECT a.*, c.name FROM attendance a JOIN children c ON c.id = a.child_id "
                           "WHERE a.day BETWEEN ? AND ?", s, e)
    lines += ["", "🧸 *Guardería*"]
    days = len({v["day"] for v in visits})
    lines.append(f"Niños por día: {round(len(visits) / days, 1) if days else 0} en promedio")
    strangers = [v for v in visits if v["authorized"] == 0]
    if strangers:
        lines.append("⚠️ Salieron con alguien fuera de su lista: " + ", ".join(
            f"{v['name']} ({day_name(date.fromisoformat(v['day']))})" for v in strangers))

    sales = app.store.all("SELECT * FROM sales WHERE substr(at, 1, 10) BETWEEN ? AND ?", s, e)
    parts = app.store.all("SELECT sp.* FROM sale_parts sp JOIN sales x ON x.id = sp.sale_id "
                          "WHERE substr(x.at, 1, 10) BETWEEN ? AND ?", s, e)
    delivered = app.store.all("SELECT crop, SUM(quintales) q FROM deliveries WHERE substr(at, 1, 10) BETWEEN ? AND ? "
                              "GROUP BY crop", s, e)
    lines += ["", "🌱 *Cosecha a su nombre*"]
    for row in delivered:
        lines.append(f"{row['crop'].capitalize()} a nombre de socias: {qq(round(row['q'], 2))}")
    if sales:
        sold = round(sum(x["quintales"] for x in sales), 2)
        lines.append(f"Vendido: {qq(sold)} por {money(sum(x['quintales'] * x['price'] for x in sales))}")
        paid = sum(1 for p in parts if p["status"] == "paid")
        lines.append(f"Pagos confirmados por ellas: {paid} de {len(parts)}")
        paid_qq = sum(p["quintales"] for p in parts if p["status"] == "paid")
        lines.append(f"Comisiones liberadas: vendedores {money(paid_qq * app.cfg.seller_commission)}, "
                     f"lideresa {money(paid_qq * app.cfg.leader_commission)}")
    if not delivered and not sales:
        lines.append("Sin entregas ni ventas esta semana.")
    for dispute in harvest.status_of(app)["reclamos"]:
        lines.append(f"⚠️ Reclamo: {dispute['name']} no recibió {money(dispute['amount'])} (venta #{dispute['sale_id']})")

    hours = metrics.recovered(app, start, end)
    lines += ["", f"⏱️ *Horas recuperadas*: {hours['total']} h en total, unas {hours['por_mujer']} h por mujer"]

    agreements = app.store.all("SELECT a.*, p.name owner FROM agreements a LEFT JOIN people p ON p.id = a.owner_id "
                               "WHERE a.status = 'open' OR a.closed_at >= ? ORDER BY a.id", s)
    if agreements:
        closed = [a for a in agreements if a["status"] == "done"]
        lines += ["", f"🤝 *Acuerdos*: {len(closed)} cumplidos de {len(agreements)}"]
        for a in agreements:
            if a["status"] == "open":
                due = f", para el {short_date(date.fromisoformat(a['due']))}" if a["due"] else ""
                lines.append(f"• Pendiente #{a['id']}: {a['text']} ({a['owner'] or 'sin responsable'}{due})")
    return "\n".join(lines)


def preview(app: App) -> str:
    """Friday: the leader reads (and hears) the summary first, and can hold it back from the group."""
    lead = people.leader(app.store)
    text = summary(app)
    if lead is None:
        return text
    week = metrics.week_of(app.today)[0].isoformat()
    app.msg.text(lead, f"{text}\n\n_Esto es lo que mandaré mañana al grupo para la asamblea._")
    audio = voice.speak(app, text, f"resumen-{week}")
    if audio:
        app.msg.audio(lead, audio)
    app.msg.poll(lead, "¿Lo mando al grupo mañana?", [("✅ Sí, mándalo", f"assembly:send:{week}"),
                                                      ("🚫 No lo mandes", f"assembly:hold:{week}")],
                 kind="assembly", voters=[lead["id"]])
    panel_url, assembly_url = web.link(app, lead, "panel"), web.link(app, None, "assembly")
    if panel_url:
        app.msg.page(lead, "📊 Tu panel, para revisar y corregir antes de la asamblea.", "Abrir mi panel", panel_url)
    if assembly_url:
        app.msg.page(lead, "📣 La página de la asamblea, para mostrarla el sábado.", "Ver la asamblea", assembly_url)
    return text


def on_vote(app: App, action: list[str], voter) -> str:
    verb, week = action[0], action[1]
    app.store.set_setting(f"assembly:{week}", verb)
    app.store.log(app.now, voter["id"], f"assembly.{verb}", week=week)
    return "Mañana lo mando al grupo." if verb == "send" else "No lo mando. Si quieres, dime qué cambiar."


def send(app: App) -> bool:
    week = metrics.week_of(app.today)[0].isoformat()
    if app.store.setting(f"assembly:{week}") == "hold":
        return False
    text = summary(app)
    if not app.store.setting("group"):
        lead = people.leader(app.store)
        if lead:
            app.msg.text(lead, "No tengo el grupo de la comunidad. Agrégame al grupo y escribe ahí "
                               "«@Comadre activa este grupo».")
        return False
    app.msg.text("grupo", f"{text}\n\n¡Nos vemos en la asamblea! 🔥")
    audio = voice.speak(app, text, f"resumen-{week}")
    if audio:
        app.msg.audio("grupo", audio)
    app.store.log(app.now, None, "assembly.sent", week=week)
    return True


def add_agreement(app: App, actor_id: int, text: str, owner_name: str = "", due: date | None = None) -> str:
    owner = people.find(app.store, owner_name) if owner_name else None
    agreement_id = app.store.run("INSERT INTO agreements (text, owner_id, due, created_at) VALUES (?, ?, ?, ?)",
                                 text, owner["id"] if owner else None, due.isoformat() if due else None,
                                 app.now.isoformat(timespec="seconds"))
    app.store.log(app.now, actor_id, "agreement.add", agreement=agreement_id, text=text,
                  owner=owner["id"] if owner else None, due=due.isoformat() if due else None)
    if owner:
        app.msg.text(owner, f"🤝 Acuerdo de la asamblea #{agreement_id}: {text}. Quedó a tu cargo"
                            + (f", para el {short_date(due)}." if due else "."))
    return f"Acuerdo #{agreement_id} anotado" + (f", a cargo de {owner['name']}" if owner else "") + \
        (f", para el {short_date(due)}" if due else "") + "."


def close_agreement(app: App, actor_id: int, agreement_id: int, outcome: str = "done") -> str:
    row = app.store.one("SELECT * FROM agreements WHERE id = ?", agreement_id)
    if row is None:
        raise ConfigError(f"No existe el acuerdo #{agreement_id}.")
    status = "dropped" if people.plain(outcome) in ("dropped", "cancelado", "se cancela", "no va") else "done"
    app.store.run("UPDATE agreements SET status = ?, closed_at = ? WHERE id = ?", status,
                  app.now.isoformat(timespec="seconds"), agreement_id)
    app.store.log(app.now, actor_id, f"agreement.{status}", agreement=agreement_id)
    return f"Acuerdo #{agreement_id} " + ("cumplido ✅." if status == "done" else "cancelado.")


def on_agreement(app: App, action: list[str], voter) -> str:
    return close_agreement(app, voter["id"], int(action[1]), "done" if action[0] == "done" else "open") \
        if action[0] == "done" else "Te lo vuelvo a recordar."


def remind_agreements(app: App) -> int:
    sent = 0
    for a in app.store.all("SELECT * FROM agreements WHERE status = 'open' AND owner_id IS NOT NULL AND due IS NOT NULL"):
        due = date.fromisoformat(a["due"])
        days = (due - app.today).days
        if not (days in (1, 0) or (days < 0 and days % 2 == 0)):
            continue
        if not app.store.fire_once("agreement", f"{a['id']}:{app.today.isoformat()}", app.now):
            continue
        owner = people.get(app.store, a["owner_id"])
        when = {1: "mañana", 0: "hoy"}.get(days, f"desde el {short_date(due)}")
        app.msg.poll(owner, f"🤝 Acuerdo #{a['id']}: {a['text']}. Vence {when}. ¿Ya está?",
                     [("✅ Ya está", f"agreement:done:{a['id']}"), ("⏳ Todavía no", f"agreement:later:{a['id']}")],
                     kind="agreement", voters=[owner["id"]])
        sent += 1
    return sent


def payroll(app: App, day: date | None = None) -> list[dict]:
    start, end = metrics.week_of(day or app.today)
    rows = app.store.all("SELECT p.id, p.name, p.roles, COUNT(w.day) days FROM people p JOIN workdays w "
                         "ON w.person_id = p.id WHERE w.day BETWEEN ? AND ? GROUP BY p.id ORDER BY p.name",
                         start.isoformat(), end.isoformat())
    return [{"nombre": r["name"], "rol": r["roles"], "dias": r["days"]} for r in rows
            if people.has(r, people.COOK, people.CAREGIVER)]


def shifts_text(app: App, start: date) -> str:
    lines = [f"🔥 *Turnos del fogón* desde el {short_date(start)}"]
    for row in kitchen.week_view(app, start):
        mark = {"done": "✅", "missed": "❌", "confirmed": "👍", "declined": "🔁"}.get(row["status"], "⏳")
        lines.append(f"{mark} {day_name(date.fromisoformat(row['day']))}: {kitchen.label(row['task'])} — {row['name']}")
    return "\n".join(lines)
