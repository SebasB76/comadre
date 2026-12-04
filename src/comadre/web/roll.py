"""The caregiver's roll call: every child on the list as a card, tapped in when they arrive and out when they leave,
with who picks them up chosen from the child's list. A photo only with the mother's yes; otherwise initials."""

from __future__ import annotations

from comadre import daycare, people
from comadre.app import hhmm, short_date
from comadre.config import ConfigError
from comadre.web import files
from comadre.web.ui import AVATAR_COLORS, Ctx, card, e, icon, initials, page, pill

ROLL_CSS = """
.kids{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:14px}
.kid{position:relative;background:var(--card);border-radius:20px;box-shadow:var(--shadow);overflow:hidden}
.kid>button.tap{display:flex;flex-direction:column;align-items:center;gap:6px;width:100%;border:0;background:none;
padding:14px 8px 12px;font:inherit;color:inherit;text-align:center;min-height:168px;touch-action:manipulation}
.kid .av{width:72px;height:72px;font-size:25px;box-shadow:0 0 0 4px #fff}
.kid b{font-size:19px;line-height:1.1}.kid small{color:var(--soft);font-size:14px}
.kid.here{background:#EEF4E4;box-shadow:inset 0 0 0 3px var(--ok)}
.kid.gone{opacity:.72}.kid.warn{background:var(--bad-bg);box-shadow:inset 0 0 0 3px var(--bad)}
.kid .more{position:absolute;top:2px;right:2px;width:48px;height:48px;border:0;border-radius:14px;
background:#FFFFFFCC;color:var(--brown);display:grid;place-items:center}
.who-list .btn{justify-content:flex-start}
.sheet h3{font-size:22px;margin:0 0 4px}
.legendrow{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 0}
"""


def _children(app) -> list:
    return app.store.all(
        "SELECT c.id, c.name, c.family_id, f.name family, a.id visit, a.arrived, a.left_at, a.picked_by, a.authorized, "
        "cp.consent, cp.photo_at FROM children c JOIN families f ON f.id = c.family_id LEFT JOIN attendance a "
        "ON a.child_id = c.id AND a.day = ? LEFT JOIN child_photos cp ON cp.child_id = c.id WHERE c.active = 1 "
        "ORDER BY c.name", app.today.isoformat())


def _face(ctx: Ctx, kid) -> str:
    if kid["consent"] == "yes" and kid["photo_at"] and daycare.photo_path(ctx.app, kid["id"]):
        src = f"{ctx.href('foto')}/{kid['id']}?v={e(kid['photo_at'])}"
        return f'<img class="av" src="{src}" alt="" loading="lazy">'
    color = AVATAR_COLORS[kid["id"] % len(AVATAR_COLORS)]
    return f'<span class="av" style="background:{color}" aria-hidden="true">{e(initials(kid["name"]))}</span>'


def _card(ctx: Ctx, kid) -> str:
    first = kid["name"].split()[0]
    if kid["left_at"]:
        cls = "kid warn" if kid["authorized"] == 0 else "kid gone"
        state = f"Se fue {hhmm(kid['left_at'])}" + (f" con {e(kid['picked_by'])}" if kid["picked_by"] else "")
        tap = f'<button class="tap" data-open="k{kid["id"]}">'
    elif kid["arrived"]:
        cls, state = "kid here", f"Llegó {hhmm(kid['arrived'])} · toca cuando se va"
        tap = f'<button class="tap" data-open="k{kid["id"]}">'
    else:
        cls, state = "kid", "Toca cuando llega"
        tap = f'<button class="tap" data-act="in" data-child="{kid["id"]}">'
    more = "" if kid["arrived"] else (f'<button class="more" data-open="k{kid["id"]}" aria-label="Foto y más de '
                                      f'{e(first)}">{icon("camera")}</button>')
    return (f'<div class="{cls}">{tap}{_face(ctx, kid)}<b>{e(first)}</b><small>{e(kid["family"])}</small>'
            f'<small>{state}</small></button>{more}</div>')


def _relation(pickup) -> str:
    return f" ({e(pickup['relation'])})" if pickup["relation"] else ""


def _sheet(ctx: Ctx, kid) -> str:
    app = ctx.app
    parts = [f'<h3>{e(kid["name"])}</h3><p class="muted" style="margin:0 0 8px">Familia {e(kid["family"])}</p>']
    if kid["arrived"] and not kid["left_at"]:
        pickups = app.store.all("SELECT * FROM pickups WHERE child_id = ? ORDER BY id", kid["id"])
        options = "".join(
            f'<button class="btn ok" data-act="out" data-child="{kid["id"]}" data-pickup="{p["id"]}">{icon("door")}'
            f'{e(p["name"])}{_relation(p)}</button>' for p in pickups)
        parts.append(f'<h2 style="margin-top:12px">{icon("door")}¿Con quién se va?</h2><div class="who-list">{options}</div>'
                     f'<form onsubmit="return false"><label class="f" for="o{kid["id"]}">Otra persona (no está en su '
                     f'lista)</label><input id="o{kid["id"]}" name="who" placeholder="Su nombre" autocomplete="off">'
                     f'<button class="btn no" data-act="out" data-child="{kid["id"]}" data-pickup="other">'
                     f'{icon("alert")}Se va con otra persona</button></form><p class="muted small">Si es otra persona, '
                     "Comadre le avisa enseguida a la mamá y a la lideresa.</p>")
    elif kid["left_at"]:
        left = f"Se fue a las {hhmm(kid['left_at'])}"
        parts.append(f'<p>{pill("ok" if kid["authorized"] else "bad", left, "door")}'
                     f'</p><p>Con {e(kid["picked_by"] or "…")}.</p>')
    else:
        parts.append(f'<button class="btn ok" data-act="in" data-child="{kid["id"]}">{icon("in")}Llegó ahora</button>')
    consent = kid["consent"] or ""
    if consent == "yes":
        parts.append(f'<h2 style="margin-top:18px">{icon("camera")}Foto</h2><p class="muted small" style="margin-top:0">'
                     "Su mamá dio permiso. Solo la ven tú y la lideresa.</p>"
                     f'<label class="photo">{icon("camera")}<span>{"Cambiar la foto" if kid["photo_at"] else "Tomar foto"}'
                     f'</span><input type="file" accept="image/*" capture="environment" data-photo="photo" data-max="480" '
                     f'data-auto="photo" data-child="{kid["id"]}"></label>')
    elif consent == "asked":
        parts.append(f'<p class="muted">{icon("wait", "s")} Le preguntamos a la mamá si su foto puede salir. '
                     "Mientras tanto, salen sus iniciales.</p>")
    elif consent == "no":
        parts.append(f'<p class="muted">{icon("lock", "s")} La mamá no dio permiso para fotos. Salen sus iniciales.</p>')
    else:
        parts.append(f'<button class="btn ghost" data-act="consent" data-child="{kid["id"]}">{icon("camera")}'
                     "Pedir permiso a la mamá para su foto</button>")
    parts.append(f'<button class="btn dark" data-close>{icon("back")}Volver a la lista</button>')
    return f'<div class="sheet" id="k{kid["id"]}" hidden><div>{"".join(parts)}</div></div>'


def daycare_page(ctx: Ctx) -> str:
    app = ctx.app
    kids = _children(app)
    here = [k for k in kids if k["arrived"] and not k["left_at"]]
    missing = [k for k in kids if not k["arrived"]]
    gone = [k for k in kids if k["left_at"]]
    alerts = [k for k in gone if k["authorized"] == 0]
    limit = app.cfg.per_caregiver * max(1, len(people.active(app.store, people.CAREGIVER)))
    body = [f'<div class="hero"><p>Aquí ahora</p><div class="big">{len(here)} niños</div>'
            f'<p>Faltan {len(missing)} · ya se fueron {len(gone)} · límite {limit}</p></div>']
    if alerts:
        body.append(card("Ojo", "alert", "".join(f'<p style="margin:4px 0">{e(k["name"])} se fue con '
                                                 f'{e(k["picked_by"] or "otra persona")}, que no está en su lista.</p>'
                                                 for k in alerts)))
    if not kids:
        body.append(card("Guardería", "child", '<p class="empty">Todavía no hay niños en la lista. La lideresa los '
                         "agrega por WhatsApp.</p>"))
    body.append('<p class="muted small" style="margin:14px 2px 0">Toca al niño cuando <b>llega</b>. Tócalo otra vez '
                "cuando <b>se va</b>, y elige con quién.</p>")
    body.append(f'<div class="kids">{"".join(_card(ctx, k) for k in kids)}</div>')
    unasked = sum(1 for k in kids if not k["consent"])
    if unasked:
        body.append(card("Fotos de los niños", "camera",
                         f'<p style="margin-top:0">A {unasked} mamás todavía no les preguntamos si la foto de su niño '
                         "puede salir en esta lista. Solo la ven la cuidadora y la lideresa.</p>"
                         f'<button class="btn ghost" data-act="consent">{icon("send")}Preguntarles por WhatsApp</button>'))
    body.append("".join(_sheet(ctx, k) for k in kids))
    title = "Guardería"
    return page(title, f"{short_date(app.today)} · {ctx.who['name'] if hasattr(ctx.who, 'keys') else ''}",
                "".join(body)).replace("</style>", ROLL_CSS + "</style>", 1)


def daycare_act(ctx: Ctx, data: dict) -> str:
    app, actor = ctx.app, ctx.actor_id
    act = data.get("act")
    child_id = int(data.get("child") or 0)
    if child_id and not app.store.one("SELECT 1 FROM children WHERE id = ? AND active = 1", child_id):
        raise ConfigError("Ese niño no está en la lista.")
    if act == "in":
        return daycare.check_in(app, actor, child_id)
    if act == "out":
        visit = app.store.one("SELECT * FROM attendance WHERE child_id = ? AND day = ?", child_id,
                              app.today.isoformat())
        if visit is None or visit["left_at"]:
            raise ConfigError("Ese niño no está en la guardería ahora.")
        pickup = str(data.get("pickup") or daycare.OTHER)
        who = " ".join(str(data.get("who") or "").split())
        if pickup == daycare.OTHER and not who:
            raise ConfigError("Escribe el nombre de la persona que se lo lleva.")
        if pickup != daycare.OTHER and not app.store.one("SELECT 1 FROM pickups WHERE id = ? AND child_id = ?",
                                                          int(pickup), child_id):
            raise ConfigError("Esa persona no está en su lista.")
        daycare.check_out(app, actor, child_id, ask=False)
        return daycare.picked(app, actor, visit["id"], pickup, who)
    if act == "consent":
        sent = daycare.ask_photo_consent(app, actor, child_id or None)
        if not sent:
            return "Ya les habíamos preguntado."
        return "Le pregunté a la mamá por WhatsApp." if child_id else f"Les pregunté a las mamás de {sent} niños."
    if act == "photo":
        return daycare.save_photo(app, actor, child_id, files.jpeg(str(data.get("photo") or "")))
    raise ConfigError("No entiendo qué guardar.")
