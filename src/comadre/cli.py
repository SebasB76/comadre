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

from comadre import (assembly, clock, demo, hermes_setup, menu, metrics, panel, people, polls, remote, scout, tools,
                     web)
from comadre.app import App, short_date
from comadre.config import ConfigError, bridge_url, data_dir, load_secrets, update_secrets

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
        phone = people.contact(senders)
        return menu.send_visitor(app, phone) if name == "visita" and phone else {}
    if name == "reloj" and people.has(who, people.LEADER) and rest:
        return {"respuesta": f"Le mandé el reloj de 24 horas a {metrics.survey_send(app, who['id'], rest)} socias."}
    return menu.answer(app, who, name)


def context(app: App, senders: list[str], chat_type: str) -> str:
    who = people.by_sender(app.store, *senders)
    if who is None:
        return (f"[Te escribe una visita: un número que la lideresa no ha registrado. Hoy es {short_date(app.today)}, "
                f"{app.now:%H:%M}. Puedes contarle qué es Comadre y el {app.cfg.name}, y lo que es de todos (turnos de "
                "la semana, eventos, totales), nunca datos de una persona: niños, plata, teléfonos. No puede anotar "
                "nada: si quiere ser parte, que le escriba «hola» y toque «Quiero ser parte», o que hable con la "
                "lideresa." + (" Está en el grupo: si nadie le habla a Comadre, contesta [silencio]." if chat_type == "group"
                              else "") + "]")
    lines = [f"[Hablas con {people.describe(app.store, who)}. Hoy es {short_date(app.today)}, "
             f"{app.now:%H:%M}. Comunidad: {app.cfg.name}.]"]
    mine = app.store.all("SELECT * FROM shifts WHERE person_id = ? AND day >= ? ORDER BY day LIMIT 2", who["id"],
                         app.today.isoformat())
    if mine:
        lines.append("[Sus próximos turnos: " + ", ".join(f"{s['task']} el {s['day']} ({s['status']})" for s in mine) + "]")
    if chat_type == "group":
        lines.append("[Estás en el grupo de la comunidad: si no te hablan y no hay nada que anotar, contesta "
                     "[silencio]. Si hablas, corto, para todos, sin plata de nadie.]")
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
    p = sub.add_parser("comando", help="una opción del menú (menu, semana, turnos, cosecha…)")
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
    sub.add_parser("buscar", help="busca ya lo que hay cerca de la comunidad y lo manda al grupo")
    p = sub.add_parser("panel")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--puerto", type=int, default=8787)
    p.add_argument("--nueva-clave", action="store_true")
    p.add_argument("--clave-web", action="store_true", help="WEB_KEY nueva: los enlaces personales de antes dejan de abrir")
    p.add_argument("--clave-agente", action="store_true")
    p = sub.add_parser("enlace", help="el enlace personal de alguien a una página")
    p.add_argument("vista", choices=sorted(web.VIEWS))
    p.add_argument("persona", nargs="*", help="su nombre; la asamblea sin nombre es la de la comunidad")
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
                poll_id = str(vote.get("encuesta", ""))
                if vote.get("votos"):
                    return out({"respuestas": polls.tally(app, poll_id, vote["votos"])})
                return out({"respuestas": polls.vote(app, poll_id, list(vote.get("opciones") or []),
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
                            "aviso los turnos, los eventos y el resumen de cada semana para la asamblea. Les leo a "
                            "todos: si no pueden ir a su turno, si hay una capacitación o una feria, díganlo aquí "
                            "nomás y yo lo anoto. Para preguntarme algo, empiecen con «Comadre».")
                else:
                    app.store.set_setting("group", "")
                    text = "Listo, ya no escribo en este grupo."
                app.store.log(app.now, who["id"], f"group.{args.accion}", chat=args.chat)
                return out({"respuesta": text})
        if args.cmd == "quien":
            with App.open() as app:
                who = people.by_sender(app.store, *args.remitente)
                group = app.store.setting("group")
                return out({"nombre": who["name"], "roles": who["roles"], "grupo": group} if who else {"grupo": group})
        if args.cmd == "contexto":
            with App.open() as app:
                return out({"contexto": context(app, args.remitente, args.tipo)})
        if args.cmd == "adjunto":
            note_attachment(args.remitente, args.ruta)
            return out({})
        if args.cmd == "buscar":
            with App.open() as app:
                print("mandé lo nuevo al grupo" if scout.run(app) else "nada nuevo (o el grupo no está activo)")
            return 0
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
            if args.clave_web:
                panel.new_key("WEB_KEY")
                print("WEB_KEY nueva guardada en secrets.env.")
                return 0
            panel.serve(args.host, args.puerto)
            return 0
        if args.cmd == "enlace":
            with App.open() as app:
                person = people.find(app.store, " ".join(args.persona)) if args.persona else None
                url = web.link(app, person, web.VIEWS[args.vista])
            if not url:
                raise ConfigError("No hay enlace: falta PANEL_URL o la clave, o esa página no es para esa persona.")
            print(url)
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

