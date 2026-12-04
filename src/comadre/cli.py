"""`comadre`: every entry point, for the plugin, the s6 services and the operator.

The plugin's commands (voto, comando, grupo, contexto, adjunto) print JSON and never need the model.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

import requests

from comadre import assembly, clock, daycare, demo, harvest, hermes_setup, metrics, panel, people, polls, remote, tools
from comadre.app import App, short_date
from comadre.config import ConfigError, bridge_url, data_dir, load_secrets, update_secrets

HELP = {
    people.LEADER: ("Soy Comadre 🔥 Te ayudo con el fogón, la guardería y la cosecha. Háblame normal o mándame un audio: "
                    "«registra a Juan Vera, socio, 0991234567», «María entregó 3 quintales de cacao», «¿quién faltó "
                    "esta semana?».\n\nAtajos: /resumen · /turnos · /ninos · /cosecha · /panel · /reloj antes"),
    people.CAREGIVER: "Soy Comadre 🧸 Atajos: /llegadas (marca quién llegó) · /salidas (quién se va) · /ninos",
    people.COOK: "Soy Comadre 🍲 Atajos: /turnos · /almuerzos. Cuando llegue un cilindro de gas, dime «gas nuevo».",
    people.MAN: "Soy Comadre 🔥 Te aviso tus turnos del fogón. Para una venta, dime cuánto vendiste, a cuánto y a quién "
                "(y mándame la foto del recibo). Atajos: /turnos",
    people.WOMAN: "Soy Comadre 🌱 Te aviso de tus niños en la guardería y de cada venta de tu cosecha. Atajos: /cosecha",
}


def out(data) -> int:
    print(json.dumps(data, ensure_ascii=False, default=str))
    return 0


def ensure_leader(app: App) -> None:
    secrets = load_secrets()
    phone = secrets.get("COMADRE_LIDERESA") or os.environ.get("COMADRE_LIDERESA", "")
    if not phone or people.leader(app.store):
        return
    name = secrets.get("COMADRE_LIDERESA_NOMBRE") or os.environ.get("COMADRE_LIDERESA_NOMBRE") or "Lideresa"
    people.add(app.store, app.now, None, name, phone, [people.LEADER, people.WOMAN], "", app.cfg.country)


def command(app: App, name: str, rest: str, senders: list[str]) -> dict:
    who = people.by_sender(app.store, *senders)
    if who is None:
        return {}
    leader = people.has(who, people.LEADER)
    if name in ("ayuda", "start", "hola"):
        role = next((r for r in people.ROLES if people.has(who, r)), people.WOMAN)
        return {"respuesta": HELP[role]}
    if name == "resumen":
        return {"respuesta": assembly.summary(app)}
    if name == "turnos":
        return {"respuesta": assembly.shifts_text(app, app.today)}
    if name in ("ninos", "niños", "guarderia") and people.has(who, people.LEADER, people.CAREGIVER):
        rows = daycare.today_view(app)
        here = [r["name"] for r in rows if r["arrived"] and not r["left_at"]]
        return {"respuesta": f"🧸 En la guardería ahora: {len(here)}" + (f"\n{', '.join(here)}" if here else "")}
    if name == "llegadas" and people.has(who, people.LEADER, people.CAREGIVER):
        n = daycare.arrivals_poll(app)
        return {"respuesta": "Todos ya llegaron." if not n else ""}
    if name == "salidas" and people.has(who, people.LEADER, people.CAREGIVER):
        n = daycare.departures_poll(app)
        return {"respuesta": "No hay niños en la guardería." if not n else ""}
    if name == "almuerzos" and people.has(who, people.LEADER, people.COOK):
        row = app.store.one("SELECT COALESCE(SUM(portions), 0) n FROM lunches WHERE day = ?", app.today.isoformat())
        return {"respuesta": f"🍲 Hoy van {row['n']} almuerzos."}
    if name == "cosecha":
        status = harvest.status_of(app, "" if leader or people.has(who, people.MAN) else who["name"])
        lines = [f"🌱 {s['socia']}: {s['por_vender_qq']:g} qq de {s['cultivo']} por vender, cobrado ${s['cobrado']:.2f}"
                 + (f", esperando ${s['por_confirmar']:.2f}" if s["por_confirmar"] else "") for s in status["socias"]]
        lines += [f"⚠️ Reclamo: {c['name']}, venta #{c['sale_id']}" for c in status["reclamos"]]
        return {"respuesta": "\n".join(lines) or "Todavía no hay cosecha registrada."}
    if name == "panel" and leader:
        url = panel.link()
        return {"respuesta": "Tu panel del fogón:", "button": {"text": "Abrir panel", "url": url}} if url else \
            {"respuesta": "El panel todavía no está configurado."}
    if name == "reloj" and leader:
        sent = metrics.survey_send(app, who["id"], rest or "antes")
        return {"respuesta": f"Le mandé el reloj de 24 horas a {sent} socias."}
    return {"respuesta": "Ese atajo no es para ti. Escribe /ayuda."}


def context(app: App, senders: list[str], chat_type: str) -> str:
    who = people.by_sender(app.store, *senders)
    if who is None:
        return ""
    lines = [f"[Hablas con {people.describe(app.store, who)}. Hoy es {short_date(app.today)}, "
             f"{app.now:%H:%M}. Comunidad: {app.cfg.name}.]"]
    mine = app.store.all("SELECT * FROM shifts WHERE person_id = ? AND day >= ? ORDER BY day LIMIT 2", who["id"],
                         app.today.isoformat())
    if mine:
        lines.append("[Sus próximos turnos: " + ", ".join(f"{s['task']} el {s['day']} ({s['status']})" for s in mine) + "]")
    if chat_type == "group":
        lines.append("[Estás en el grupo de la comunidad: contesta corto, para todos, sin datos de plata de nadie.]")
    return "\n".join(lines)


def note_attachment(senders: list[str], path: str) -> None:
    file = data_dir() / "adjuntos.json"
    try:
        notes = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        notes = []
    with App.open() as app:
        who = people.by_sender(app.store, *senders)
        if who is None:
            return
        notes = (notes if isinstance(notes, list) else [])[-50:] + [
            {"phone": who["phone"], "path": path, "at": app.now.isoformat(timespec="seconds")}]
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")


def hand_over(app: App, phone: str, name: str, family: str = "") -> str:
    """The leader role goes to `phone`; whoever held it keeps their other roles."""
    new = people.add(app.store, app.now, None, name, phone, [people.LEADER, people.WOMAN], family, app.cfg.country)
    for old in people.active(app.store, people.LEADER):
        if old["id"] != new["id"]:
            roles = [r for r in people.roles_of(old) if r != people.LEADER] or [people.WOMAN]
            app.store.run("UPDATE people SET roles = ? WHERE id = ?", ",".join(roles), old["id"])
            app.store.log(app.now, None, "leader.handover", old=old["id"], new=new["id"])
    update_secrets({"COMADRE_LIDERESA": new["phone"], "COMADRE_LIDERESA_NOMBRE": name})
    return f"{name} es la lideresa. En el próximo arranque Comadre la nombra así en su forma de hablar."


def doctor(app: App) -> dict:
    try:
        bridge = requests.get(f"{bridge_url()}/health", timeout=3).json().get("status", "?")
    except (requests.RequestException, ValueError):
        bridge = "sin puente"
    lead = people.leader(app.store)
    return {"lideresa": lead["name"] if lead else None, "personas": len(people.active(app.store)),
            "ninos": app.store.one("SELECT COUNT(*) n FROM children WHERE active = 1")["n"],
            "grupo": bool(app.store.setting("group")), "whatsapp": bridge, "ahora": app.now.isoformat(),
            "reloj_ultimo": dict(app.store.one("SELECT * FROM fired ORDER BY at DESC LIMIT 1") or {}),
            "panel": bool(panel.link())}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["remoto"]:
        return remote.main(argv[1:])
    parser = argparse.ArgumentParser(prog="comadre")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hermes", help="prepara el perfil de Hermes (cada arranque)")
    sub.add_parser("mcp", help="las herramientas del modelo (las arranca Hermes)")
    p = sub.add_parser("voto", help="un voto en una encuesta (JSON por stdin)")
    p = sub.add_parser("comando", help="un atajo /…")
    p.add_argument("nombre")
    p.add_argument("resto", nargs="?", default="")
    p.add_argument("--remitente", action="append", default=[])
    p = sub.add_parser("grupo", help="activar o desactivar el grupo de la comunidad")
    p.add_argument("accion", choices=["activar", "desactivar"])
    p.add_argument("chat")
    p.add_argument("--remitente", action="append", default=[])
    p = sub.add_parser("quien", help="quién escribe: nombre, roles y el grupo de la comunidad")
    p.add_argument("--remitente", action="append", default=[])
    p = sub.add_parser("contexto")
    p.add_argument("--remitente", action="append", default=[])
    p.add_argument("--tipo", default="dm")
    p = sub.add_parser("adjunto")
    p.add_argument("ruta")
    p.add_argument("--remitente", action="append", default=[])
    p = sub.add_parser("reloj", help="lo programado: --servicio (s6) o una vuelta")
    p.add_argument("--servicio", action="store_true")
    p = sub.add_parser("panel")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--puerto", type=int, default=8787)
    p.add_argument("--nueva-clave", action="store_true")
    p.add_argument("--clave-agente", action="store_true")
    p = sub.add_parser("demo", help="crea la comunidad de ejemplo (--borrar la quita)")
    p.add_argument("--roles", default="lideresa,socia")
    p.add_argument("--borrar", action="store_true")
    p = sub.add_parser("lideresa", help="pasa el rol de lideresa a otra persona")
    p.add_argument("telefono")
    p.add_argument("nombre")
    p.add_argument("--familia", default="")
    p = sub.add_parser("perfil", help="la foto y el nombre del número de WhatsApp")
    p.add_argument("--nombre", default="Comadre")
    p.add_argument("--foto", default=str(Path(__file__).resolve().parents[2] / "hermes" / "whatsapp" / "comadre.png"))
    p = sub.add_parser("simular", help="vive los últimos días de la demo")
    p.add_argument("--dias", type=int, default=6)
    sub.add_parser("resumen")
    sub.add_parser("doctor")
    p = sub.add_parser("persona", help="registra a alguien sin el modelo")
    p.add_argument("nombre")
    p.add_argument("telefono")
    p.add_argument("roles")
    p.add_argument("--familia", default="")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "mcp":
            return tools.serve()
        if args.cmd == "hermes":
            with App.open() as app:
                ensure_leader(app)
                clock.first_run_marks(app)
            print("• Comadre en Hermes: " + (", ".join(hermes_setup.setup()) or "sin cambios"))
            return 0
        if args.cmd == "voto":
            vote = json.loads(sys.stdin.read() or "{}")
            with App.open() as app:
                return out({"respuestas": polls.vote(app, str(vote.get("encuesta", "")), list(vote.get("opciones") or []),
                                                     *vote.get("remitentes", []))})
        if args.cmd == "comando":
            with App.open() as app:
                return out(command(app, args.nombre.lower().lstrip("/"), args.resto, args.remitente))
        if args.cmd == "grupo":
            with App.open() as app:
                who = people.by_sender(app.store, *args.remitente)
                if not people.has(who, people.LEADER):
                    return out({})
                if args.accion == "activar":
                    app.store.set_setting("group", args.chat)
                    text = (f"🔥 ¡Hola, comunidad! Soy Comadre, la ayudante de {people.first_name(who)}. Por aquí les "
                            "aviso los turnos, el resumen de cada semana para la asamblea y las novedades. "
                            "Para hablarme, menciónenme: @Comadre.")
                else:
                    app.store.set_setting("group", "")
                    text = "Listo, ya no escribo en este grupo."
                app.store.log(app.now, who["id"], f"group.{args.accion}", chat=args.chat)
                return out({"respuesta": text})
        if args.cmd == "quien":
            with App.open() as app:
                who = people.by_sender(app.store, *args.remitente)
                return out({"nombre": who["name"], "roles": who["roles"], "grupo": app.store.setting("group")}
                           if who else {})
        if args.cmd == "contexto":
            with App.open() as app:
                return out({"contexto": context(app, args.remitente, args.tipo)})
        if args.cmd == "adjunto":
            note_attachment(args.remitente, args.ruta)
            return out({})
        if args.cmd == "reloj":
            if args.servicio:
                clock.serve()
                return 0
            with App.open() as app:
                return out({"corrio": clock.tick(app)})
        if args.cmd == "panel":
            if args.nueva_clave:
                panel.new_key("PANEL_KEY")
                print("PANEL_KEY nueva guardada en secrets.env. El enlace: /p/<PANEL_KEY> en el dominio del panel.")
                return 0
            if args.clave_agente:
                print(panel.new_key("AGENT_KEY"))
                return 0
            panel.serve(args.host, args.puerto)
            return 0
        if args.cmd == "demo" and args.borrar:
            with App.open() as app:
                print(demo.wipe(app))
            return 0
        if args.cmd == "lideresa":
            with App.open() as app:
                print(hand_over(app, args.telefono, args.nombre, args.familia))
            return 0
        if args.cmd == "perfil":
            response = requests.post(f"{bridge_url()}/comadre-profile", json={"name": args.nombre,
                                     "imagePath": args.foto}, timeout=60)
            print(response.status_code, response.text)
            return 0 if response.ok else 1
        if args.cmd == "demo":
            with App.open() as app:
                secrets = load_secrets()
                phone = secrets.get("COMADRE_LIDERESA") or os.environ.get("COMADRE_LIDERESA") or demo.demo_phone(0)
                name = secrets.get("COMADRE_LIDERESA_NOMBRE") or os.environ.get("COMADRE_LIDERESA_NOMBRE") or "Lideresa"
                print(demo.seed(app, phone, name, people.parse_roles(args.roles)))
            return 0
        if args.cmd == "simular":
            with App.open() as app:
                for line in demo.simulate(app, args.dias):
                    print(line)
            return 0
        if args.cmd == "resumen":
            with App.open() as app:
                print(assembly.summary(app))
            return 0
        if args.cmd == "doctor":
            with App.open() as app:
                return out(doctor(app))
        if args.cmd == "persona":
            with App.open() as app:
                person = people.add(app.store, app.now, None, args.nombre, args.telefono,
                                    people.parse_roles(args.roles), args.familia, app.cfg.country)
                print(people.describe(app.store, person))
            return 0
    except ConfigError as exc:
        print(f"Comadre: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())

