"""What a person can ask for without typing: «hola» (or «menú», «ayuda», an empty audio) brings a poll with the
options for their role, and each tap answers right away, without the model. Anything else they say or send as an
audio goes to Comadre as usual.
"""

from __future__ import annotations

from datetime import date

from comadre import assembly, daycare, harvest, kitchen, metrics, panel, people
from comadre.app import App, short_date

INTRO = {
    people.LEADER: "Hola, {name} 🔥 ¿Qué quieres ver? Toca una opción, o háblame normal o con un audio.",
    people.CAREGIVER: "Hola, {name} 🧸 ¿Qué necesitas? Toca una opción, o mándame un audio.",
    people.COOK: "Hola, {name} 🍲 ¿Qué necesitas? Toca una opción, o mándame un audio.",
    people.MAN: "Hola, {name} 🔥 ¿Qué necesitas? Toca una opción, o mándame un audio.",
    people.WOMAN: "Hola, {name} 🌱 ¿Qué quieres ver? Toca una opción, o mándame un audio.",
}
OPTIONS = {
    people.LEADER: [("📋 Cómo va la semana", "semana"), ("🔥 Turnos", "turnos"), ("🧸 Niños hoy", "ninos"),
                    ("🌱 Cosecha", "cosecha"), ("📱 Mi panel", "panel"), ("📣 Mandar un aviso al grupo", "aviso")],
    people.CAREGIVER: [("🧸 Pasar lista", "lista"), ("✋ Quién llegó", "llegadas"), ("👋 Quién se va", "salidas"),
                       ("👀 Niños ahora", "ninos")],
    people.COOK: [("🔥 Turnos de hoy", "turnos"), ("🍲 Almuerzos de hoy", "almuerzos"), ("🛢️ Llegó gas nuevo", "gas")],
    people.MAN: [("🔥 Mis turnos", "mis_turnos"), ("⚖️ Pesar y entregar", "entrega"), ("💰 Contar una venta", "venta"),
                 ("⏱️ Mi reloj del día", "reloj")],
    people.WOMAN: [("🌱 Mi cosecha y mi plata", "mi_cosecha"), ("🧸 Mis niños hoy", "mis_ninos"),
                   ("⏱️ Mi reloj del día", "reloj"), ("🔥 Turnos de la semana", "turnos")],
}
GREETINGS = {"hola", "holi", "ola", "buenas", "buenos dias", "buenas tardes", "buenas noches", "menu", "ayuda",
             "opciones", "inicio", "comadre", "hola comadre", "que puedo hacer", "start", "ayuda comadre"}
ALIASES = {"ayuda": "menu", "start": "menu", "hola": "menu", "resumen": "semana", "niños": "ninos",
           "guarderia": "ninos"}


VISITOR_INTRO = ("Hola 🔥 Soy Comadre, la ayudante de la lideresa del {community}: llevo los turnos del fogón, la "
                 "guardería y la cosecha a nombre de cada mujer. ¿Qué quieres saber? Toca una opción, o pregúntame.")
VISITOR_OPTIONS = [("🔥 ¿Qué es Comadre?", "que_es"), ("📊 Cómo va el fogón esta semana", "fogon"),
                   ("🙋 Quiero ser parte", "unirme")]


def send_visitor(app: App, phone: str) -> dict:
    app.msg.poll(phone, VISITOR_INTRO.format(community=app.cfg.name),
                 [(label, f"visit:{key}") for label, key in VISITOR_OPTIONS], kind="visit", voters=[])
    return {}


def on_visit(app: App, key: str, phone: str) -> str | None:
    if key == "que_es":
        return ("🔥 En el {c} una cocina saca el almuerzo para 25 familias y los niños se quedan al lado con una "
                "cuidadora. Los hombres hacen turnos de leña, agua y ollas. Y el cacao y el maíz de cada mujer se "
                "venden a su nombre: la plata le llega a ella.\n\nYo le ayudo a la lideresa: recuerdo los turnos, "
                "aviso a cada mamá de sus niños, le cuento a cada socia lo que se vendió a su nombre y armo el resumen "
                "para la asamblea. Todo con botones y audios.").format(c=app.cfg.name)
    if key == "fogon":
        url = _link(app, None, "assembly")
        if not url:
            return assembly.summary(app)
        app.msg.page(phone, "📊 Así va el fogón esta semana: turnos, almuerzos, guardería y la cosecha a nombre de "
                            "ellas.", "Ver la semana", url)
        return None
    if key == "unirme":
        lead = people.leader(app.store)
        if lead:
            number = f"El número +{phone}" if "@" not in phone else "Alguien que WhatsApp no me deja ver su número"
            app.msg.text(lead, f"🙋 {number} quiere ser parte del {app.cfg.name}. Si es de la comunidad, dime su "
                               "nombre, su número, su rol y su familia y lo registro.")
        app.store.log(app.now, None, "visit.join", phone=phone)
        return "🙌 Listo, le avisé a la lideresa. Ella te registra y ahí te empiezo a avisar lo tuyo."
    return None


def role_of(who) -> str:
    return next((r for r in people.ROLES if people.has(who, r)), people.WOMAN)


def is_greeting(text: str) -> bool:
    return people.plain(text).strip(" .,!¡¿?😊🙂👋🙏") in GREETINGS


def send(app: App, who) -> dict:
    role = role_of(who)
    app.msg.poll(who, INTRO[role].format(name=people.first_name(who)),
                 [(label, f"menu:{key}") for label, key in OPTIONS[role]], kind="menu", voters=[who["id"]])
    return {}


def on_vote(app: App, action: list[str], voter) -> str | None:
    result = answer(app, voter, action[0])
    if result.get("button"):
        return f"{result.get('respuesta', '')}\n{result['button']['url']}".strip()
    return result.get("respuesta") or None


def _link(app: App, who, view: str) -> str | None:
    try:
        from comadre import web
    except ImportError:
        return None
    return web.link(app, who, view)


def _with_link(app: App, who, view: str, text: str, missing: str, button: str = "Abrir") -> dict:
    url = _link(app, who, view)
    if not url:
        return {"respuesta": missing}
    app.msg.page(who, text, button, url)
    return {}


def answer(app: App, who, key: str) -> dict:
    key = ALIASES.get(key, key)
    leader = people.has(who, people.LEADER)
    if key == "menu":
        return send(app, who)
    if key == "semana":
        return {"respuesta": assembly.summary(app)}
    if key == "turnos":
        return {"respuesta": assembly.shifts_text(app, app.today)}
    if key == "mis_turnos":
        mine = app.store.all("SELECT * FROM shifts WHERE person_id = ? AND day >= ? ORDER BY day LIMIT 4", who["id"],
                             app.today.isoformat())
        if not mine:
            return {"respuesta": "🔥 No tienes turnos en estos días."}
        return {"respuesta": "🔥 Tus turnos:\n" + "\n".join(
            f"• {kitchen.label(s['task'])} el {short_date(date.fromisoformat(s['day']))}" for s in mine)}
    if key == "ninos" and people.has(who, people.LEADER, people.CAREGIVER):
        rows = daycare.today_view(app)
        here = [r["name"] for r in rows if r["arrived"] and not r["left_at"]]
        return {"respuesta": f"🧸 En la guardería ahora: {len(here)}" + (f"\n{', '.join(here)}" if here else "")}
    if key == "mis_ninos":
        family = people.family_name(app.store, who["family_id"])
        rows = [r for r in daycare.today_view(app) if r["family"] == family]
        if not rows:
            return {"respuesta": "🧸 Hoy no hay niños tuyos en la guardería."}
        return {"respuesta": "\n".join(
            f"🧸 {r['name']}: " + ("todavía no llega" if not r["arrived"] else
                                  f"llegó a las {r['arrived'][11:16]}" + (f", salió a las {r['left_at'][11:16]}"
                                                                          if r["left_at"] else ", está ahí"))
            for r in rows)}
    if key == "llegadas" and people.has(who, people.LEADER, people.CAREGIVER):
        return {"respuesta": "Todos ya llegaron." if not daycare.arrivals_poll(app) else ""}
    if key == "salidas" and people.has(who, people.LEADER, people.CAREGIVER):
        return {"respuesta": "No hay niños en la guardería." if not daycare.departures_poll(app) else ""}
    if key == "lista" and people.has(who, people.LEADER, people.CAREGIVER):
        return _with_link(app, who, "daycare", "🧸 Tu lista de la guardería: toca a cada niño cuando llega y cuando se va.",
                          "La lista todavía no está lista. Usa «Quién llegó» y «Quién se va».", "Abrir la lista")
    if key == "almuerzos" and people.has(who, people.LEADER, people.COOK):
        row = app.store.one("SELECT COALESCE(SUM(portions), 0) n FROM lunches WHERE day = ?", app.today.isoformat())
        return {"respuesta": f"🍲 Hoy van {row['n']} almuerzos."}
    if key == "gas" and people.has(who, people.LEADER, people.COOK):
        return {"respuesta": kitchen.new_gas(app, who["id"])}
    if key == "cosecha" and leader:
        status = harvest.status_of(app, "")
        lines = [f"🌱 {s['socia']}: {s['por_vender_qq']:g} qq de {s['cultivo']} por vender, cobrado ${s['cobrado']:.2f}"
                 + (f", esperando ${s['por_confirmar']:.2f}" if s["por_confirmar"] else "") for s in status["socias"]]
        lines += [f"⚠️ Reclamo: {c['name']}, venta #{c['sale_id']}" for c in status["reclamos"]]
        return {"respuesta": "\n".join(lines) or "Todavía no hay cosecha registrada."}
    if key in ("mi_cosecha", "cosecha"):
        status = harvest.status_of(app, who["name"])
        lines = [f"🌱 {s['por_vender_qq']:g} qq de {s['cultivo']} por vender · te llegaron ${s['cobrado']:.2f}"
                 + (f" · falta que confirmes ${s['por_confirmar']:.2f}" if s["por_confirmar"] else "")
                 for s in status["socias"]]
        text = "\n".join(lines) or "🌱 Todavía no hay cosecha a tu nombre."
        url = _link(app, who, "harvest")
        if not url:
            return {"respuesta": text}
        app.msg.page(who, text, "Ver mi cosecha", url)
        return {}
    if key == "panel" and leader:
        url = _link(app, who, "panel") or panel.link()
        if not url:
            return {"respuesta": "El panel todavía no está configurado."}
        app.msg.page(who, "📱 Tu panel del fogón: turnos, guardería, cosecha y acuerdos, con botones para corregir.",
                     "Abrir mi panel", url)
        return {}
    if key == "aviso" and leader:
        return {"respuesta": "📣 Dime o mándame un audio con el aviso, y lo mando al grupo de la comunidad."}
    if key == "entrega" and people.has(who, people.LEADER, people.MAN):
        return _with_link(app, who, "weigh", "⚖️ Anota lo que pesaste, a nombre de cada socia, y las ventas.",
                          "⚖️ Mándame un audio: de quién es, cuántos quintales y de qué (cacao o maíz).")
    if key == "venta" and people.has(who, people.LEADER, people.MAN):
        return {"respuesta": "💰 Mándame un audio: cuántos quintales vendiste, a cuánto el quintal y a quién. "
                             "Si tienes foto del recibo, mándala también."}
    if key == "reloj":
        url = _link(app, who, "clock")
        if url:
            app.msg.page(who, "⏱️ Pinta en el reloj en qué se te va el día. Son dos minutos.", "Pintar mi día", url)
            return {}
        if leader:
            return {"respuesta": f"Le mandé el reloj de 24 horas a {metrics.survey_send(app, who['id'], 'antes')} socias."}
        return {"respuesta": "⏱️ El reloj todavía no está listo."}
    return {"respuesta": "Eso no es para ti. Si lo necesitas, háblalo con la lideresa."}
