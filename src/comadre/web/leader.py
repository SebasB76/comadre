"""The leader's panel, with what she can act on today, and the week's page for the Saturday assembly (no one's own
money on it: that stays in each woman's page)."""

from __future__ import annotations

from datetime import date, timedelta

from comadre import assembly, daycare, harvest, kitchen, metrics, people, scout, web
from comadre.app import day_name, hhmm, money, qq, short_date
from comadre.config import ConfigError, data_dir
from comadre.web.member import _comparison
from comadre.web.ui import Ctx, card, e, icon, page, pill

TASK_ICON = {"leña": "fire", "agua": "drop", "ollas": "pot"}
SHIFT = {"done": ("ok", "Cumplió", "check"), "missed": ("bad", "Faltó", "x"), "confirmed": ("ok", "Confirmó", "check"),
         "declined": ("bad", "No puede: buscando quién cubra", "alert"), "scheduled": ("wait", "Sin confirmar", "wait")}

PANEL_CSS = """
.chips{display:flex;flex-wrap:wrap;gap:6px}.split.three .stat b{font-size:25px}
.acts3{display:grid;grid-template-columns:repeat(auto-fit,minmax(100px,1fr));gap:8px;margin-top:10px}
.who-row{display:flex;align-items:center;gap:12px}.who-row .t{width:46px;height:46px;border-radius:14px;flex:none;
display:grid;place-items:center;background:#F3DCC4;color:var(--terra)}
.num{display:grid;grid-template-columns:1fr auto;gap:4px 12px;align-items:center;padding:10px 0;
border-top:1px solid var(--line)}.num:first-of-type{border-top:0}.num b{font-size:22px}.num .bar{grid-column:1/-1}
textarea{width:100%;min-height:84px;border:2px solid var(--line);border-radius:14px;padding:10px 14px;
font:600 18px var(--f);color:var(--ink);background:#fff}
@media (min-width:900px){main{max-width:1120px;display:grid;grid-template-columns:1fr 1fr;gap:0 18px;
align-items:start}main>.wide{grid-column:1/-1}main>.card{margin:8px 0}.big{font-size:64px}
body.show{font-size:22px}body.show h2{font-size:28px}}
"""


def week(app) -> dict:
    """The week so far, the way the assembly counts it (assembly.summary): shifts count once they are marked."""
    start, _ = metrics.week_of(app.today)
    end = app.today
    s, t = start.isoformat(), end.isoformat()
    shifts = [x for x in app.store.all("SELECT s.*, p.name FROM shifts s JOIN people p ON p.id = s.person_id "
                                       "WHERE s.day BETWEEN ? AND ? ORDER BY s.day", s, t)
              if x["day"] < t or x["status"] in ("done", "missed")]
    visits = app.store.all("SELECT a.*, c.name FROM attendance a JOIN children c ON c.id = a.child_id "
                           "WHERE a.day BETWEEN ? AND ?", s, t)
    days = len({v["day"] for v in visits})
    sales = app.store.all("SELECT * FROM sales WHERE substr(at, 1, 10) BETWEEN ? AND ?", s, t)
    parts = app.store.all("SELECT sp.owner_id, sp.sale_id, sp.status, SUM(sp.quintales) q FROM sale_parts sp JOIN "
                          "sales x ON x.id = sp.sale_id WHERE substr(x.at, 1, 10) BETWEEN ? AND ? "
                          "GROUP BY sp.sale_id, sp.owner_id", s, t)
    delivered = app.store.all("SELECT crop, SUM(quintales) q, COUNT(DISTINCT owner_id) women FROM deliveries WHERE "
                              "substr(at, 1, 10) BETWEEN ? AND ? GROUP BY crop", s, t)
    paid_qq = sum(p["q"] for p in parts if p["status"] == "paid")
    agreements = app.store.all("SELECT a.*, p.name owner FROM agreements a LEFT JOIN people p ON p.id = a.owner_id "
                               "WHERE a.status = 'open' OR a.closed_at >= ? ORDER BY a.id", s)
    return {
        "start": start, "end": end,
        "shifts": len(shifts), "done": sum(1 for x in shifts if x["status"] == "done"),
        "missed": [x for x in shifts if x["status"] == "missed"],
        "covered": sorted({x["name"] for x in shifts if x["original_id"]}),
        "lunches": app.store.one("SELECT COALESCE(SUM(portions), 0) n FROM lunches WHERE day BETWEEN ? AND ?", s, t)["n"],
        "kids_per_day": round(len(visits) / days, 1) if days else 0, "daycare_days": days,
        "strangers": [v for v in visits if v["authorized"] == 0],
        "delivered": [dict(r) for r in delivered],
        "sold_qq": round(sum(x["quintales"] for x in sales), 2),
        "sold_usd": round(sum(x["quintales"] * x["price"] for x in sales), 2),
        "parts": len(parts), "paid": sum(1 for p in parts if p["status"] == "paid"),
        "seller_commission": round(paid_qq * app.cfg.seller_commission, 2),
        "leader_commission": round(paid_qq * app.cfg.leader_commission, 2),
        "disputes": app.store.one("SELECT COUNT(DISTINCT sale_id || ':' || owner_id) n FROM sale_parts "
                                  "WHERE status = 'disputed'")["n"],
        "hours": metrics.recovered(app, start, start + timedelta(days=6)),
        "agreements": agreements,
    }


def _bar(part: int, whole: int) -> str:
    return f'<div class="bar"><i style="width:{(part / whole * 100) if whole else 0:.0f}%"></i></div>'


def _shift_row(shift, day: date, today: bool) -> str:
    kind, text, ic = SHIFT.get(shift["status"], ("off", shift["status"], "wait"))
    buttons = []
    if today and shift["status"] != "done":
        buttons.append(f'<button class="btn sm ok" data-act="shift_done" data-shift="{shift["id"]}">'
                       f'{icon("check", "s")}Cumplió</button>')
    if today and shift["status"] != "missed":
        buttons.append(f'<button class="btn sm no" data-act="shift_missed" data-shift="{shift["id"]}">'
                       f'{icon("x", "s")}Faltó</button>')
    if shift["status"] in ("scheduled", "declined"):
        buttons.append(f'<button class="btn sm ghost" data-act="shift_remind" data-shift="{shift["id"]}">'
                       f'{icon("bell", "s")}Recordar</button>')
    actions = f'<div class="acts3">{"".join(buttons)}</div>' if buttons else ""
    return (f'<li><div class="who-row"><span class="t">{icon(TASK_ICON.get(shift["task"], "fire"))}</span><span '
            f'class="grow"><b>{e(shift["task"].capitalize())}</b> · {e(shift["name"])}<br>{pill(kind, text, ic)}'
            f"</span></div>{actions}</li>")


def panel_page(ctx: Ctx) -> str:
    app = ctx.app
    today, tomorrow = app.today, app.today + timedelta(days=1)
    w = week(app)
    kids = daycare.today_view(app)
    here = [k for k in kids if k["arrived"] and not k["left_at"]]
    lunches = app.store.one("SELECT COALESCE(SUM(portions), 0) n FROM lunches WHERE day = ?", today.isoformat())["n"]
    body = [f'<div class="split three wide" style="grid-template-columns:repeat(3,1fr);margin-top:-12px">'
            f'<div class="stat"><b>{lunches}</b><span>almuerzos hoy</span></div>'
            f'<div class="stat"><b>{len(here)}</b><span>niños ahora</span></div>'
            f'<div class="stat"><b>{w["hours"]["por_mujer"]:g} h</b><span>recuperadas por mujer</span></div></div>']

    shifts = kitchen.shifts_on(app, today)
    later = [s for s in kitchen.shifts_on(app, tomorrow) if s["status"] in ("scheduled", "declined")]
    rows = "".join(_shift_row(s, today, True) for s in shifts)
    rows += (f'<li><h3 style="margin:4px 0 0">Mañana, {e(day_name(tomorrow))}</h3></li>'
             + "".join(_shift_row(s, tomorrow, False) for s in later)) if later else ""
    body.append(card("Turnos de hoy", "fire", f'<ul class="list">{rows}</ul>' if rows else
                     '<p class="empty">Hoy no hay turnos.</p>'))

    present = "".join(f'<span class="pill ok">{e(k["name"].split()[0])} · {hhmm(k["arrived"])}</span>' for k in here)
    strangers = "".join(f'<li class="line">{icon("alert")}<span class="grow"><b>{e(k["name"])}</b> salió con '
                        f'{e(k["picked_by"] or "otra persona")}, fuera de su lista</span></li>'
                        for k in kids if k["authorized"] == 0)
    gone = sum(1 for k in kids if k["left_at"])
    body.append(card("Guardería", "child",
                     f'<p class="muted" style="margin-top:0">{len(here)} aquí · {gone} ya se fueron · '
                     f'{len(kids) - len(here) - gone} no vinieron</p><ul class="list">{strangers}</ul>'
                     f'<div class="chips">{present}</div>'
                     f'<a class="btn ghost" style="margin-top:12px" href="{ctx.href("guarderia")}">{icon("child")}'
                     "Abrir la lista de la guardería</a>"))

    body.append(_harvest_card(ctx))
    body.append(_agreements_card(ctx, w))
    body.append(_numbers_card(w))
    body.append(_hours_card(app, w))
    assembly_url = web.link(app, None, "assembly") or ctx.href("asamblea")
    body.append(f'<div class="nav wide" style="margin:14px 0"><a href="{e(assembly_url)}">{icon("people")}Página de '
                f'la asamblea</a><a href="{ctx.href("pesar")}">{icon("scale")}Pesar y vender</a>'
                f'<a href="{ctx.href("guarderia")}">{icon("child")}Guardería</a><a href="{ctx.href("reloj")}">'
                f'{icon("clock")}Mi reloj de 24 horas</a></div>')
    body.append(_log_card(app))
    subtitle = f"{ctx.who['name'] if hasattr(ctx.who, 'keys') else ''} · {short_date(today)}"
    return page(app.cfg.name, subtitle, "".join(body)).replace("</style>", PANEL_CSS + "</style>", 1)


def _harvest_card(ctx: Ctx) -> str:
    app = ctx.app
    disputes = app.store.all("SELECT sp.sale_id, sp.owner_id, p.name, SUM(sp.amount) amount, s.crop, v.name seller "
                             "FROM sale_parts sp JOIN people p ON p.id = sp.owner_id JOIN sales s ON s.id = sp.sale_id "
                             "JOIN people v ON v.id = s.seller_id WHERE sp.status = 'disputed' "
                             "GROUP BY sp.sale_id, sp.owner_id ORDER BY sp.sale_id")
    waiting = app.store.all("SELECT sp.sale_id, sp.owner_id, p.name, SUM(sp.amount) amount, s.crop, s.at "
                            "FROM sale_parts sp JOIN people p ON p.id = sp.owner_id JOIN sales s ON s.id = sp.sale_id "
                            "WHERE sp.status = 'pending' GROUP BY sp.sale_id, sp.owner_id ORDER BY s.at")
    rows = "".join(
        f'<li><div class="line"><span class="grow"><b>{e(d["name"])}</b> dice que no le llegó<br><span class="muted '
        f'small">Venta #{d["sale_id"]} de {e(d["crop"])}, vendió {e(d["seller"])}</span></span><span class="amount">'
        f'{money(d["amount"])}</span></div><div class="btns"><button class="btn sm ok" data-act="resolve" '
        f'data-sale="{d["sale_id"]}" data-owner="{d["owner_id"]}">{icon("check", "s")}Ya le llegó</button><a '
        f'class="btn sm ghost" href="tel:{e(_phone(app, d["owner_id"]))}">{icon("phone", "s")}Llamarla</a></div></li>' for d in disputes)
    rows += "".join(
        f'<li><div class="line"><span class="grow"><b>{e(p["name"])}</b><br><span class="muted small">Venta '
        f'#{p["sale_id"]} · {e(p["crop"])} · desde el {short_date(date.fromisoformat(p["at"][:10]))}</span></span>'
        f'<span class="amount">{money(p["amount"])}</span></div><div class="btns">'
        f'{pill("wait", "Sin contestar", "wait")}<button class="btn sm ghost" data-act="payment_remind" '
        f'data-sale="{p["sale_id"]}" data-owner="{p["owner_id"]}">{icon("bell", "s")}Preguntarle</button></div></li>'
        for p in waiting)
    stock = harvest.status_of(app)["socias"]
    left = {}
    for s in stock:
        left[s["cultivo"]] = left.get(s["cultivo"], 0) + s["por_vender_qq"]
    have = " · ".join(f"{qq(v)} de {e(c)}" for c, v in left.items() if v) or "nada"
    claims = f"{len(disputes)} reclamo" + ("s" if len(disputes) > 1 else "")
    title = f"Cosecha a su nombre · {claims}" if disputes else "Cosecha a su nombre"
    return card(title, "sprout", f'<p class="muted" style="margin-top:0">Por vender: {have}.</p>'
                + (f'<ul class="list">{rows}</ul>' if rows else '<p class="empty">Todas contestaron si les llegó su '
                   "plata.</p>")
                + f'<a class="btn ghost" style="margin-top:12px" href="{ctx.href("pesar")}">{icon("scale")}Registrar '
                  "entrega o venta</a>")


def _phone(app, person_id: int) -> str:
    person = people.get(app.store, person_id)
    return f"+{person['phone']}" if person and person["phone"] else ""


def _agreements_card(ctx: Ctx, w: dict) -> str:
    app = ctx.app
    rows = "".join(
        f'<li><b>#{a["id"]}</b> {e(a["text"])}<br><span class="muted small">{e(a["owner"] or "sin responsable")}'
        + (f' · para el {short_date(date.fromisoformat(a["due"]))}' if a["due"] else "") + "</span>"
        + (f'<div class="btns"><button class="btn sm ok" data-act="agreement_done" data-agreement="{a["id"]}">'
           f'{icon("check", "s")}Cumplido</button><button class="btn sm ghost" data-act="agreement_drop" '
           f'data-agreement="{a["id"]}">{icon("x", "s")}Ya no va</button></div>' if a["status"] == "open" else
           f'<br>{pill("ok" if a["status"] == "done" else "off", "Cumplido" if a["status"] == "done" else "Cancelado")}')
        + "</li>" for a in w["agreements"])
    owners = "".join(f'<option value="{e(p["name"])}">{e(p["name"])}</option>' for p in people.active(app.store))
    form = (f'<details style="margin-top:8px"><summary>{icon("plus", "s")} Anotar un acuerdo nuevo</summary>'
            f'<form onsubmit="return false"><label class="f" for="at">¿Qué acordaron?</label><textarea id="at" '
            f'name="text" required placeholder="Arreglar el techo de la cocina"></textarea>'
            f'<label class="f" for="ao">¿Quién se encarga?</label><select id="ao" name="owner"><option value="">'
            f'Nadie en especial</option>{owners}</select><label class="f" for="ad">¿Para cuándo?</label>'
            f'<input id="ad" type="date" name="due" min="{app.today.isoformat()}">'
            f'<button class="btn ok" style="margin-top:14px" data-act="agreement_add">{icon("flag")}Guardar acuerdo'
            "</button></form></details>")
    return card("Acuerdos", "flag", (f'<ul class="list">{rows}</ul>' if rows else
                                    '<p class="empty">No hay acuerdos abiertos.</p>') + form)


def _numbers_card(w: dict) -> str:
    rows = [("Turnos cumplidos", f'{w["done"]} de {w["shifts"]}', _bar(w["done"], w["shifts"])),
            ("Almuerzos servidos", str(w["lunches"]), ""),
            ("Niños por día en la guardería", f'{w["kids_per_day"]:g}', "")]
    rows += [(f"{d['crop'].capitalize()} a nombre de {d['women']} socias", qq(d["q"]), "") for d in w["delivered"]]
    if w["parts"]:
        rows += [("Vendido", f'{qq(w["sold_qq"])} · {money(w["sold_usd"])}', ""),
                 ("Pagos que ellas confirmaron", f'{w["paid"]} de {w["parts"]}', _bar(w["paid"], w["parts"])),
                 ("Comisiones liberadas", f'{money(w["seller_commission"] + w["leader_commission"])}', "")]
    body = "".join(f'<div class="num"><span>{e(label)}</span><b>{e(value)}</b>{bar}</div>' for label, value, bar in rows)
    return card(f"La semana · {short_date(w['start'])} a hoy", "chart", body)


def _hours_card(app, w: dict) -> str:
    h = w["hours"]
    body = (f'<div class="split"><div class="stat"><b>{h["total"]:g} h</b><span>en total, {h["familias"]} familias'
            f'</span></div><div class="stat"><b>{h["por_mujer"]:g} h</b><span>por mujer</span></div></div>'
            f'<p class="muted small">{h["cocina"]:g} h que no cocinaron en casa y {h["cuidado"]:g} h de niños en la '
            "guardería.</p>")
    clocks = "".join(_comparison(app, period) for period in metrics.PERIODS)
    return card("Horas recuperadas", "clock", body) + clocks


def _log_card(app) -> str:
    log = app.store.all("SELECT l.*, p.name FROM log l LEFT JOIN people p ON p.id = l.actor_id ORDER BY l.id DESC "
                        "LIMIT 40")
    rows = "".join(f'<li class="small"><span class="muted">{e(r["at"][5:16].replace("T", " "))}</span> '
                   f'<b>{e(r["name"] or "Comadre")}</b> {e(r["action"])}</li>' for r in log)
    outbox = app.store.all("SELECT * FROM outbox ORDER BY id DESC LIMIT 30")
    demo = "".join(f'<li class="small"><span class="muted">{e(o["at"][11:16])} → …{e(o["chat"].split("@")[0][-3:])}'
                   f"</span> {e(o['text'][:160])}</li>" for o in outbox)
    return (card("Registro", "receipt", f'<details><summary>Lo último que se anotó</summary><ul class="list">{rows}</ul>'
                 "</details>", "wide")
            + (card("Mensajes de la demo", "send", f'<details><summary>Lo que recibió la gente de la demo</summary>'
                    f'<ul class="list">{demo}</ul></details>', "wide") if demo else ""))


def remind_shift(app, actor_id: int | None, shift_id: int) -> str:
    """The leader nudges the man with a shift: the same poll as the evening reminder."""
    shift = app.store.one("SELECT s.*, p.name FROM shifts s JOIN people p ON p.id = s.person_id WHERE s.id = ?",
                          shift_id)
    if shift is None:
        raise ConfigError("Ese turno no existe.")
    person = people.get(app.store, shift["person_id"])
    day = date.fromisoformat(shift["day"])
    when = "hoy" if day == app.today else ("mañana" if day == app.today + timedelta(days=1) else
                                           f"el {short_date(day)}")
    app.msg.poll(person, f"{people.first_name(person)}, {when} te toca {kitchen.label(shift['task'])} en el fogón. "
                         "¿Confirmas?",
                 [("✅ Ahí estaré", f"shift:confirm:{shift_id}"), ("❌ No puedo", f"shift:decline:{shift_id}")],
                 kind="shift", voters=[person["id"]])
    app.store.log(app.now, actor_id, "shift.remind", shift=shift_id, person=person["id"])
    return f"Le pregunté a {shift['name']} si viene."


def panel_act(ctx: Ctx, data: dict) -> str:
    app, actor = ctx.app, ctx.actor_id
    if actor is None:
        raise ConfigError("No hay lideresa registrada.")
    act = data.get("act")
    if act in ("shift_done", "shift_missed"):
        shift = app.store.one("SELECT s.*, p.name FROM shifts s JOIN people p ON p.id = s.person_id WHERE s.id = ?",
                              int(data.get("shift") or 0))
        if shift is None:
            raise ConfigError("Ese turno no existe.")
        status = "done" if act == "shift_done" else "missed"
        kitchen.set_status(app, actor, date.fromisoformat(shift["day"]), shift["task"], status)
        if status == "done":
            app.store.run("INSERT OR IGNORE INTO workdays (day, person_id) VALUES (?, ?)", shift["day"],
                          shift["person_id"])
        return f"Anotado: {shift['name']} {'cumplió' if status == 'done' else 'faltó'} {shift['task']}."
    if act == "shift_remind":
        return remind_shift(app, actor, int(data.get("shift") or 0))
    if act == "resolve":
        owner = people.get(app.store, int(data.get("owner") or 0))
        if owner is None:
            raise ConfigError("No encuentro a esa socia.")
        return harvest.resolve(app, actor, int(data.get("sale") or 0), owner["name"], "pagado")
    if act == "payment_remind":
        return harvest.remind_one(app, actor, int(data.get("sale") or 0), int(data.get("owner") or 0))
    if act in ("agreement_done", "agreement_drop"):
        return assembly.close_agreement(app, actor, int(data.get("agreement") or 0),
                                        "done" if act == "agreement_done" else "cancelado")
    if act == "agreement_add":
        text = " ".join(str(data.get("text") or "").split())
        if not text:
            raise ConfigError("Escribe qué acordaron.")
        due = date.fromisoformat(data["due"]) if data.get("due") else None
        return assembly.add_agreement(app, actor, text, str(data.get("owner") or ""), due)
    raise ConfigError("No entiendo qué guardar.")


def audio_path(app):
    path = data_dir() / "audio" / f"resumen-{metrics.week_of(app.today)[0].isoformat()}.mp3"
    return path if path.is_file() else None


def assembly_page(ctx: Ctx) -> str:
    app = ctx.app
    w = week(app)
    h = w["hours"]
    body = [f'<div class="hero wide"><p>Horas que las mujeres recuperaron esta semana</p><div class="big">'
            f'{h["total"]:g} horas</div><p>Unas {h["por_mujer"]:g} horas por mujer · {h["cocina"]:g} h sin cocinar en '
            f'casa · {h["cuidado"]:g} h de niños cuidados</p></div>']
    if audio_path(app):
        body.append(card("Escuchar el resumen", "play", f'<audio controls preload="none" style="width:100%" '
                                                       f'src="{ctx.href("audio")}"></audio>', "wide"))
    missed = "".join(f"<li>{e(x['task'].capitalize())} · {e(day_name(date.fromisoformat(x['day'])))} · "
                     f"{e(x['name'])}</li>" for x in w["missed"])
    fogon = (f'<div class="num"><span>Turnos cumplidos</span><b>{w["done"]} de {w["shifts"]}</b>'
             f'{_bar(w["done"], w["shifts"])}</div><div class="num"><span>Almuerzos servidos</span><b>{w["lunches"]}'
             "</b></div>"
             + (f'<p style="margin:10px 0 0">{icon("people", "s")} Cubrieron a un compañero: '
                f'<b>{e(", ".join(w["covered"]))}</b> 🙌</p>' if w["covered"] else "")
             + (f'<h3>Faltaron</h3><ul class="small">{missed}</ul>' if missed else ""))
    body.append(card("Fogón", "fire", fogon))
    strangers = ", ".join(f"{v['name']} ({day_name(date.fromisoformat(v['day']))})" for v in w["strangers"])
    body.append(card("Guardería", "child",
                     f'<div class="num"><span>Niños por día, en promedio</span><b>{w["kids_per_day"]:g}</b></div>'
                     f'<div class="num"><span>Días abiertos</span><b>{w["daycare_days"]}</b></div>'
                     + (f'<p class="warn" style="color:var(--bad);font-weight:700">{icon("alert", "s")} Salieron con '
                        f"alguien fuera de su lista: {e(strangers)}</p>" if strangers else "")))
    crops = "".join(f'<div class="num"><span>{e(d["crop"].capitalize())} a nombre de {d["women"]} socias</span><b>'
                    f'{qq(d["q"])}</b></div>' for d in w["delivered"])
    sold = (f'<div class="num"><span>Vendido</span><b>{qq(w["sold_qq"])}</b></div>'
            f'<div class="num"><span>Pagos que ellas confirmaron</span><b>{w["paid"]} de {w["parts"]}</b>'
            f'{_bar(w["paid"], w["parts"])}</div><div class="num"><span>Comisiones liberadas</span><b>'
            f'{money(w["seller_commission"] + w["leader_commission"])}</b></div>') if w["parts"] else ""
    disputes = (f'<p style="color:var(--bad);font-weight:700">{icon("alert", "s")} {w["disputes"]} '
                f'{"reclamo" if w["disputes"] == 1 else "reclamos"} por resolver en la asamblea.</p>'
                if w["disputes"] else "")
    body.append(card("Cosecha a su nombre", "sprout", (crops + sold + disputes) or
                     '<p class="empty">Sin entregas ni ventas esta semana.</p>'))
    for period in metrics.PERIODS:
        body.append(_comparison(app, period))
    if w["agreements"]:
        done = sum(1 for a in w["agreements"] if a["status"] == "done")
        rows = "".join(
            f'<li class="line">{icon("check" if a["status"] == "done" else "flag")}<span class="grow">{e(a["text"])}'
            f'<br><span class="muted small">{e(a["owner"] or "sin responsable")}'
            + (f' · para el {short_date(date.fromisoformat(a["due"]))}' if a["due"] and a["status"] == "open" else "")
            + "</span></span></li>" for a in w["agreements"] if a["status"] != "dropped")
        body.append(card(f"Acuerdos · {done} cumplidos de {len(w['agreements'])}", "flag",
                         f'<ul class="list">{rows}</ul>'))
    body.append('<p class="foot wide">La plata de cada socia no sale aquí: cada una la ve en su propia página.</p>')
    script = "if(innerWidth>=900)document.body.classList.add('show');"
    title = "La semana"
    subtitle = f"{app.cfg.name} · {short_date(w['start'])} a {short_date(w['end'])}"
    return page(title, subtitle, "".join(body), script=script).replace("</style>", PANEL_CSS + "</style>", 1)


def assembly_act(ctx: Ctx, data: dict) -> str:
    raise ConfigError("Esta página es solo para mirar.")



FIND_LABEL = {"evento": "Evento", "capacitacion": "Capacitación", "convocatoria": "Convocatoria", "bono": "Bono o ayuda",
              "alerta": "Alerta", "feria": "Feria"}


def finds_page(ctx: Ctx) -> str:
    finds = scout.recent(ctx.app)
    body = [f'<div class="hero wide"><p>Lo que Comadre encontró cerca de la comunidad</p><div class="big">'
            f'{len(finds)} {"novedad" if len(finds) == 1 else "novedades"}</div><p>Eventos, capacitaciones, ferias, '
            "bonos y avisos de este mes. Si quieren ir a algo, díganle a Comadre en el grupo y lo anota.</p></div>"]
    for f in finds:
        when = short_date(date.fromisoformat(f["fecha"])) if f["fecha"] else ""
        meta = " · ".join(x for x in (when, f["lugar"], f["fuente"]) if x)
        body.append(card(f["titulo"], "calendar" if f["fecha"] else "bell",
                         f'<p>{pill("bad" if f["tipo"] == "alerta" else "ok", FIND_LABEL.get(f["tipo"], "Novedad"))}</p>'
                         f'<p>{e(f["por_que"])}</p><p class="muted small">{e(meta)}</p>'
                         f'<a class="btn ghost" href="{e(f["url"])}" target="_blank" rel="noopener">'
                         f'{icon("next")}Leer más</a>'))
    if not finds:
        body.append(card("Nada nuevo por ahora", "search", '<p class="empty">Cada día busco de nuevo.</p>'))
    return page("Novedades", ctx.app.cfg.name, "".join(body))
