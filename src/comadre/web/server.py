"""Routes of the pages, served by the panel's HTTP server (panel.py):

- GET  /v/<token>[/<view>]     a person's page; without a view, the first one their roles open
- POST /v/<token>/<view>       an action, JSON {act, …} → {ok, msg}
- GET  /v/<token>/foto/<id>    a child's photo (caregiver or leader, with the mother's yes)
- GET  /v/<token>/audio        the week's summary as audio
- /p/<PANEL_KEY>[/<view>]      the same, as the current leader (the panel's old link keeps working)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from comadre import daycare, people, web
from comadre.app import App
from comadre.config import ConfigError
from comadre.web import leader, member, roll, scale
from comadre.web.ui import Ctx
from comadre.whatsapp import SendError

log = logging.getLogger(__name__)
MAX_ACTION = 8 * 1024 * 1024
PAGES = {
    "harvest": (member.harvest_page, member.harvest_act),
    "clock": (member.clock_page, member.clock_act),
    "panel": (leader.panel_page, leader.panel_act),
    "daycare": (roll.daycare_page, roll.daycare_act),
    "weigh": (scale.weigh_page, scale.weigh_act),
    "assembly": (leader.assembly_page, leader.assembly_act),
    "finds": (leader.finds_page, leader.assembly_act),
}
HOME_ORDER = ("panel", "daycare", "weigh", "harvest", "clock", "assembly")
KEEP = {"clock"}  # the clock keeps its painting on screen after saving


@dataclass
class Reply:
    status: int
    body: bytes = b""
    kind: str = "text/plain; charset=utf-8"
    headers: dict = field(default_factory=dict)


NOT_FOUND = Reply(404, "no encontrado".encode())


def _json(data: dict, status: int = 200) -> Reply:
    return Reply(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")


def handle(method: str, prefix: str, token: str | None, rest: list[str], query: dict, body: bytes) -> Reply:
    """`token` is the link's token, or None for the panel's key (already checked by panel.py), which acts as the
    current leader; `rest` is the path after `prefix`."""
    with App.open() as app:
        who = people.leader(app.store) if token is None else web.resolve(app.store, token)
        if who is None:
            return NOT_FOUND
        ctx = Ctx(app, who, prefix, query)
        if not rest:
            view = next((v for v in HOME_ORDER if web.allowed(who, v)), "")
            return Reply(302, headers={"Location": f"{prefix}/{web.SLUGS[view]}"}) if view else NOT_FOUND
        if method == "GET" and rest[0] == "foto" and len(rest) == 2 and rest[1].isdigit():
            path = daycare.photo_path(app, int(rest[1])) if web.allowed(who, "daycare") else None
            return Reply(200, path.read_bytes(), "image/jpeg", {"Cache-Control": "private, max-age=86400"}) \
                if path else NOT_FOUND
        if method == "GET" and rest == ["audio"]:
            path = leader.audio_path(app)
            return Reply(200, path.read_bytes(), "audio/mpeg") if path else NOT_FOUND
        view = web.VIEWS.get(rest[0])
        if len(rest) != 1 or view is None or not web.allowed(who, view):
            return NOT_FOUND
        render, act = PAGES[view]
        if method == "GET":
            return Reply(200, render(ctx).encode(), "text/html; charset=utf-8")
        return _act(ctx, view, act, body)


def _act(ctx: Ctx, view: str, act, body: bytes) -> Reply:
    if not body or len(body) > MAX_ACTION:
        return _json({"ok": False, "msg": "No llegó nada. Prueba otra vez."}, 400)
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        return _json({"ok": False, "msg": "No llegó bien. Prueba otra vez."}, 400)
    try:
        message = act(ctx, data)
    except ConfigError as exc:
        return _json({"ok": False, "msg": str(exc)}, 400)
    except SendError as exc:
        log.error("web %s: %s", view, exc)
        return _json({"ok": True, "msg": "Quedó guardado, pero WhatsApp no respondió: el aviso no salió."})
    except Exception:
        log.exception("web %s %s", view, data.get("act"))
        return _json({"ok": False, "msg": "Algo falló de nuestro lado. Avísale a la lideresa."}, 500)
    return _json({"ok": True, "msg": message, "keep": view in KEEP})
