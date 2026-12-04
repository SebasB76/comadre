"""The model's tools (`comadre mcp`, the MCP server Hermes starts): what the leader, the caregiver, the cooks and
the members can ask for in their own words or voice notes.

Each call carries who is talking (`_actor`, set by the plugin from WhatsApp, never by the model), and each tool
checks that person's roles: only the leader manages people and agreements, only the caregiver or the leader marks
children, a man reports only his own sales and a woman sees only her own harvest.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta

from comadre import assembly, community, daycare, harvest, kitchen, metrics, people, scout
from comadre.app import App, short_date
from comadre.config import ConfigError, data_dir
from comadre.mcp_server import Server, Tool, ToolError

LEADER, CAREGIVER, COOK, WOMAN, MAN = people.LEADER, people.CAREGIVER, people.COOK, people.WOMAN, people.MAN
EVIDENCE_MINUTES = 15


class Session:
    def __init__(self):
        self.actor = ""


def _ahead(text: str | None, app: App) -> date | None:
    """«mañana», «el lunes», «12 de diciembre» or an ISO date, looking forward: what «no puedo ir el lunes» means."""
    if not text:
        return None
    words = people.plain(text)
    names = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
    first = words.replace("el ", "").split()[0] if words.strip() else ""
    if first in names:
        return app.today + timedelta(days=(names.index(first) + 1 - app.today.isoweekday()) % 7)
    if words in ("pasado manana",):
        return app.today + timedelta(days=2)
    return _day(text, app)


def _day(text: str | None, app: App) -> date:
    if not text:
        return app.today
    words = people.plain(text)
    if words in ("hoy",):
        return app.today
    if words in ("ayer",):
        return app.today - timedelta(days=1)
    if words in ("manana",):
        return app.today + timedelta(days=1)
    names = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
    if words.split()[0] in names:  # the last such day, today included
        back = (app.today.isoweekday() - 1 - names.index(words.split()[0])) % 7
        return app.today - timedelta(days=back)
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ToolError(f"No entiendo la fecha «{text}»: usa AAAA-MM-DD, hoy, ayer, mañana o un día de la semana.")


def _evidence(app: App, actor) -> str:
    """A photo the person sent in the last minutes (the plugin notes each one), kept as the sale's evidence."""
    try:
        notes = json.loads((data_dir() / "adjuntos.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    for note in reversed(notes if isinstance(notes, list) else []):
        if note.get("phone") == actor["phone"] and note.get("path"):
            at = datetime.fromisoformat(note.get("at", "1970-01-01T00:00:00"))
            if app.now - at <= timedelta(minutes=EVIDENCE_MINUTES):
                return str(note["path"])
    return ""


def build(session: Session) -> Server:
    def guarded(roles: tuple[str, ...] | None, fn):
        def handler(args: dict):
            with App.open() as app:
                actor = people.by_sender(app.store, *session.actor.split("|"))
                if actor is None:
                    raise ToolError("Este número no está registrado: no puede anotar ni ver datos de nadie. Que la "
                                    "lideresa lo registre.")
                if roles and not people.has(actor, *roles):
                    raise ToolError(f"{actor['name']} no puede hacer esto: es para {', '.join(roles)}.")
                try:
                    return fn(app, actor, args)
                except ConfigError as exc:
                    raise ToolError(str(exc)) from None
        return handler

    def tool(name, description, roles, fn, properties=None, required=None, read_only=False):
        return Tool(name, description, guarded(roles, fn), properties or {}, required or [], read_only)

    S = {"type": "string"}
    N = {"type": "number"}

    def add_person(app, actor, a):
        roles = people.parse_roles(a["roles"])
        person = people.add(app.store, app.now, actor["id"], a["name"], a.get("phone", ""), roles, a.get("family", ""),
                            app.cfg.country)
        if person.get("phone") and a.get("welcome", True):
            app.msg.text(person, f"👋 Hola, {people.first_name(person)}. Soy Comadre, la ayudante de "
                                 f"{people.first_name(actor)} en el {app.cfg.name}. Por aquí te aviso tus turnos y "
                                 "lo tuyo. Puedes escribirme o mandarme un audio.")
        return f"Registrada: {people.describe(app.store, person)}."

    def list_people(app, actor, a):
        role = people.parse_roles(a["role"])[0] if a.get("role") else None
        return [{"nombre": p["name"], "roles": p["roles"], "familia": people.family_name(app.store, p["family_id"]),
                 "tiene_whatsapp": bool(p["phone"])} for p in people.active(app.store, role)]

    def remove_person(app, actor, a):
        person = people.find(app.store, a["name"])
        people.remove(app.store, app.now, actor["id"], person["id"])
        return f"{person['name']} ya no está en Comadre (su historial se queda)."

    def add_child(app, actor, a):
        return daycare.add_child(app, actor["id"], a["name"], a["family"], a.get("pickups") or [])

    def add_pickup(app, actor, a):
        child = daycare.find_child(app, a["child"])
        daycare.add_pickup(app, actor["id"], child["id"], a["person"])
        return f"Ahora {a['person']} puede recoger a {child['name']}."

    def shifts(app, actor, a):
        start = _day(a.get("from_day"), app)
        kitchen.plan(app, start, 7, actor["id"])
        rows = kitchen.week_view(app, start)
        if not people.has(actor, LEADER, COOK):
            rows = [r for r in rows if r["person_id"] == actor["id"]]
        return {"turnos": [{"dia": short_date(date.fromisoformat(r["day"])), "tarea": r["task"], "quien": r["name"],
                            "estado": r["status"], "cubrio_a": r["original"]} for r in rows]}

    def correct_shift(app, actor, a):
        return kitchen.set_status(app, actor["id"], _day(a["day"], app), a["task"], a["status"], a.get("person", ""))

    def contribution(app, actor, a):
        return kitchen.contribution(app, actor["id"], a["family"], a.get("kind", ""), a.get("description", ""),
                                    float(a.get("amount") or 0))

    def gas(app, actor, a):
        return kitchen.new_gas(app, actor["id"])

    def workday(app, actor, a):
        return kitchen.workday(app, actor["id"], a["person"], _day(a.get("day"), app))

    def daycare_today(app, actor, a):
        rows = daycare.today_view(app)
        if not people.has(actor, LEADER, CAREGIVER):
            rows = [r for r in rows if r["family"] == people.family_name(app.store, actor["family_id"])]
        return {"ninos": rows, "ahora": app.now.isoformat(timespec="minutes")}

    def child_arrived(app, actor, a):
        child = daycare.find_child(app, a["child"])
        return daycare.check_in(app, actor["id"], child["id"])

    def child_left(app, actor, a):
        return daycare.pickup_by_name(app, actor["id"], a["child"], a["with_whom"])

    def child_note(app, actor, a):
        return daycare.note(app, actor["id"], a["child"], a["text"])

    def delivery(app, actor, a):
        return harvest.delivery(app, actor["id"], a["woman"], a["crop"], float(a["quintales"]), a.get("weigher", ""))

    def sale(app, actor, a):
        seller = a.get("seller") if people.has(actor, LEADER) and a.get("seller") else actor["name"]
        return harvest.sale(app, actor["id"], seller, a["crop"], float(a["quintales"]), float(a["price_per_quintal"]),
                            a.get("buyer", ""), a.get("women") or None, _evidence(app, actor))

    def harvest_status(app, actor, a):
        if people.has(actor, LEADER, MAN):
            return harvest.status_of(app, a.get("woman", ""))
        return harvest.status_of(app, actor["name"])

    def resolve(app, actor, a):
        return harvest.resolve(app, actor["id"], int(a["sale"]), a["woman"], a["outcome"])

    def floor(app, actor, a):
        return harvest.set_floor(app, actor["id"], a["crop"], float(a["price"]))

    def summary(app, actor, a):
        return assembly.summary(app, _day(a.get("day"), app))

    def add_agreement(app, actor, a):
        due = _day(a["due"], app) if a.get("due") else None
        return assembly.add_agreement(app, actor["id"], a["text"], a.get("owner", ""), due)

    def close_agreement(app, actor, a):
        return assembly.close_agreement(app, actor["id"], int(a["id"]), a.get("outcome", "done"))

    def agreements(app, actor, a):
        rows = app.store.all("SELECT a.*, p.name owner FROM agreements a LEFT JOIN people p ON p.id = a.owner_id "
                             "ORDER BY a.status = 'open' DESC, a.id DESC LIMIT 40")
        return [{"id": r["id"], "acuerdo": r["text"], "responsable": r["owner"], "para": r["due"],
                 "estado": r["status"]} for r in rows]

    def send_message(app, actor, a):
        to = a["to"]
        if people.plain(to) in ("grupo", "el grupo", "comunidad", "todos"):
            if not app.store.setting("group"):
                raise ToolError("No tengo el grupo: que la lideresa escriba «@Comadre activa este grupo» en él.")
            app.msg.text("grupo", a["text"])
            target = "el grupo"
        elif people.plain(to) in ("socios", "hombres", "socias", "mujeres"):
            role = MAN if people.plain(to) in ("socios", "hombres") else WOMAN
            for person in people.active(app.store, role):
                app.msg.text(person, a["text"])
            target = f"todos los {to}"
        else:
            person = people.find(app.store, to)
            app.msg.text(person, a["text"])
            target = person["name"]
        app.store.log(app.now, actor["id"], "message", to=target, text=a["text"])
        return f"Mandado a {target}."

    def cant_make(app, actor, a):
        return kitchen.cant_make(app, actor, _ahead(a.get("day"), app))

    def cover(app, actor, a):
        return kitchen.volunteer(app, actor, _ahead(a.get("day"), app) or app.today, a.get("task", ""))

    def add_event(app, actor, a):
        try:
            starts = datetime.fromisoformat(a["starts_at"])
        except ValueError:
            raise ToolError("starts_at va como AAAA-MM-DDTHH:MM, por ejemplo 2026-12-10T09:00.") from None
        return community.add_event(app, actor["id"], a["title"], starts, a.get("place", ""))

    def cancel_event(app, actor, a):
        return community.cancel_event(app, actor["id"], int(a["event_id"]))

    def events(app, actor, a):
        return community.upcoming(app)

    def findings(app, actor, a):
        return scout.recent(app)

    def survey(app, actor, a):
        sent = metrics.survey_send(app, actor["id"], a.get("period", "antes"))
        return f"Le mandé las dos preguntas del reloj de 24 horas a {sent} socias."

    def hours(app, actor, a):
        start, end = metrics.week_of(_day(a.get("day"), app))
        return {"semana": f"{short_date(start)} – {short_date(end)}", **metrics.recovered(app, start, end),
                "encuesta_reloj_24h": metrics.survey_result(app), "sueldos_dias": assembly.payroll(app, start)}

    def audit(app, actor, a):
        rows = app.store.all("SELECT l.*, p.name FROM log l LEFT JOIN people p ON p.id = l.actor_id "
                             "ORDER BY l.id DESC LIMIT ?", int(a.get("limit") or 30))
        return [{"cuando": r["at"], "quien": r["name"] or "Comadre", "que": r["action"],
                 "detalle": json.loads(r["details"])} for r in rows]

    def panel_link(app, actor, a):
        from comadre import panel
        url = panel.link()
        if not url:
            raise ToolError("El panel no está configurado (falta PANEL_KEY o COMADRE_PANEL_URL).")
        return f"Tu panel: {url}"

    everyone = None
    tools = [
        tool("add_person", "Register someone in the community or add a role to them. roles: lideresa, cuidadora, "
             "cocinera, socia, socio (several allowed, comma separated). family: the household's surname, which links "
             "mothers, fathers and children.", (LEADER,), add_person,
             {"name": S, "phone": {**S, "description": "WhatsApp number, 09… or with country code; empty if none"},
              "roles": S, "family": S, "welcome": {"type": "boolean"}}, ["name", "roles"]),
        tool("list_people", "Everyone registered, optionally only one role.", (LEADER,), list_people, {"role": S},
             read_only=True),
        tool("remove_person", "Take someone out (their history stays).", (LEADER,), remove_person, {"name": S}, ["name"]),
        tool("add_child", "Add a child to the daycare list. pickups: who else may pick them up, each «Name, relation» "
             "(the family's mothers are added on their own).", (LEADER, CAREGIVER), add_child,
             {"name": S, "family": S, "pickups": {"type": "array", "items": S}}, ["name", "family"]),
        tool("add_pickup", "Allow one more person to pick up a child: person is «Name, relation».", (LEADER,), add_pickup,
             {"child": S, "person": S}, ["child", "person"]),
        tool("shifts", "The fogón's shifts for 7 days from from_day (default today), planned fairly when missing. A man "
             "sees only his own.", everyone, shifts, {"from_day": S}, read_only=True),
        tool("correct_shift", "Fix a shift: status cumplió | faltó | confirmado | pendiente; person if someone else did "
             "it. day: AAAA-MM-DD, hoy, ayer or a weekday name.", (LEADER,), correct_shift,
             {"day": S, "task": S, "status": S, "person": S}, ["day", "task", "status"]),
        tool("record_contribution", "A family's contribution to the fogón: kind cuota (cash, amount in USD) or especie "
             "(food, description).", (LEADER, COOK), contribution,
             {"family": S, "kind": S, "description": S, "amount": N}, ["family"]),
        tool("new_gas_cylinder", "A new gas cylinder was connected today.", (LEADER, COOK), gas),
        tool("record_workday", "A paid worker (cook, caregiver) worked that day.", (LEADER,), workday,
             {"person": S, "day": S}, ["person"]),
        tool("daycare_today", "Who is in the daycare today, since when, who left and with whom.", everyone,
             daycare_today, read_only=True),
        tool("child_arrived", "A child arrived at the daycare now.", (LEADER, CAREGIVER), child_arrived, {"child": S},
             ["child"]),
        tool("child_left", "A child left the daycare now with_whom (the name as said: «su abuela Carmen»). Checked "
             "against the child's pickup list; a stranger alerts the mother and the leader.", (LEADER, CAREGIVER),
             child_left, {"child": S, "with_whom": S}, ["child", "with_whom"]),
        tool("child_note", "A note about a child (ate, slept, a fever…); it goes to the mother too.",
             (LEADER, CAREGIVER), child_note, {"child": S, "text": S}, ["child", "text"]),
        tool("record_delivery", "A woman delivered her harvest: it is recorded in HER name and she gets a receipt.",
             (LEADER, MAN), delivery, {"woman": S, "crop": S, "quintales": N, "weigher": S},
             ["woman", "crop", "quintales"]),
        tool("report_sale", "A man sold harvest: quintales at price_per_quintal (USD) to buyer. It is split over the "
             "women's stock (only `women`'s if given); each woman is asked whether her money arrived. A photo the "
             "seller sent in the last minutes is kept as evidence. Only the leader may name another seller.",
             (LEADER, MAN), sale, {"crop": S, "quintales": N, "price_per_quintal": N, "buyer": S, "seller": S,
                                   "women": {"type": "array", "items": S}},
             ["crop", "quintales", "price_per_quintal"]),
        tool("harvest_status", "Delivered, sold, collected and waiting per woman, and open payment claims. A woman "
             "sees only her own.", everyone, harvest_status, {"woman": S}, read_only=True),
        tool("resolve_payment", "Settle a payment claim: outcome pagado (it arrived) or reclamo (still missing).",
             (LEADER,), resolve, {"sale": N, "woman": S, "outcome": S}, ["sale", "woman", "outcome"]),
        tool("set_floor_price", "The minimum price per quintal of a crop; a sale below it alerts the leader.",
             (LEADER,), floor, {"crop": S, "price": N}, ["crop", "price"]),
        tool("week_summary", "The week's summary for the assembly (shifts, lunches, daycare, harvest, hours "
             "recovered, agreements).", everyone, summary, {"day": S}, read_only=True),
        tool("add_agreement", "An assembly agreement, with who answers for it and by when (due).", (LEADER,),
             add_agreement, {"text": S, "owner": S, "due": S}, ["text"]),
        tool("close_agreement", "Mark an agreement done, or cancelled (outcome cancelado).", (LEADER,),
             close_agreement, {"id": N, "outcome": S}, ["id"]),
        tool("agreements", "The agreements, open first.", everyone, agreements, read_only=True),
        tool("send_message", "Send a message from the leader: to «grupo» (the community group), «socios», «socias», "
             "or one person by name.", (LEADER,), send_message, {"to": S, "text": S}, ["to", "text"]),
        tool("cant_make_shift", "The person talking cannot do their own shift (on day, if they said which: «mañana», "
             "«el lunes»). Comadre asks the group who covers and tells the leader.", (MAN, LEADER), cant_make,
             {"day": S}),
        tool("cover_shift", "The person talking offers to cover a shift someone could not do (day, task leña|agua|ollas "
             "if said). The first to offer gets it.", (MAN, LEADER), cover, {"day": S, "task": S}),
        tool("add_event", "A community event someone announced (a training, a fair, a minga, a visit, a meeting): title, "
             "starts_at as YYYY-MM-DDTHH:MM, place. Comadre announces it in the group and reminds the day before and "
             "that morning. Only record what was actually announced, with its date and time.", everyone, add_event,
             {"title": S, "starts_at": S, "place": S}, ["title", "starts_at"]),
        tool("cancel_event", "Cancel an event by its id (see events); the group is told.", (LEADER,), cancel_event,
             {"event_id": S}, ["event_id"]),
        tool("events", "The coming community events.", everyone, events, read_only=True),
        tool("findings", "What Comadre found on the internet this month near the community (trainings, fairs, calls, "
             "bonuses, alerts), with its link.", everyone, findings, read_only=True),
        tool("send_survey", "Send the «24-hour clock» survey to every woman: period antes (week 0) or despues.",
             (LEADER,), survey, {"period": S}),
        tool("hours_recovered", "Hours the women got back that week, the survey before and after, and the paid "
             "workers' days.", (LEADER,), hours, {"day": S}, read_only=True),
        tool("audit_log", "The latest records: who recorded what and when (it is never edited).", (LEADER,), audit,
             {"limit": N}, read_only=True),
        tool("panel_link", "The link to the leader's panel (open it in WhatsApp).", (LEADER,), panel_link,
             read_only=True),
    ]
    return Server("comadre", "0.1.0", tools, on_actor=lambda actor: setattr(session, "actor", actor))


def serve() -> int:
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    return build(Session()).serve()
