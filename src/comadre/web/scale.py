"""«Pesar y entregar»: the man who weighs (or the leader) records a woman's delivery in her name, and a sale split
over the women's stock, with big buttons instead of typing."""

from __future__ import annotations

import json
from datetime import date

from comadre import harvest, people
from comadre.app import money, qq, short_date
from comadre.config import ConfigError
from comadre.web import files
from comadre.web.ui import Ctx, avatar, card, e, icon, page

SCALE_CSS = """
.who{display:block;margin:0}.who[hidden]{display:none}.who input{position:absolute;opacity:0;pointer-events:none}
.who>span{display:flex;align-items:center;gap:12px;min-height:64px;padding:6px 10px;border-radius:16px;font-weight:700}
.who input:checked+span{background:var(--brown);color:#fff}
.who input:focus-visible+span{outline:3px solid #B4502E88}
.picker{max-height:52vh;overflow:auto;border-radius:16px;background:#fff;box-shadow:inset 0 0 0 2px var(--line);
padding:4px;margin-top:8px}
.total{display:flex;justify-content:space-between;align-items:baseline;margin-top:14px;font-size:18px}
.total b{font-size:30px}.warn{color:var(--bad);font-weight:700;margin:8px 0 0}
.submit{margin-top:22px}
"""


def _stock(app) -> dict[str, float]:
    return {crop: round(sum(harvest.remaining(app, d["id"]) for d in app.store.all(
        "SELECT id FROM deliveries WHERE crop = ?", crop)), 2) for crop in app.cfg.crops}


def _crops(app, name: str) -> str:
    return "".join(f'<label><input type="radio" name="{name}" value="{e(c)}"{" checked" if i == 0 else ""}>'
                   f'<span>{icon("cacao" if "cacao" in c else "sprout")}{e(c.capitalize())}</span></label>'
                   for i, c in enumerate(app.cfg.crops))


def _stepper(name: str, value: float, label: str) -> str:
    return (f'<label class="f" for="{name}">{label}</label><div class="step">'
            f'<button type="button" data-step="-0.5" aria-label="Menos medio quintal">{icon("minus")}</button>'
            f'<input id="{name}" name="{name}" inputmode="decimal" value="{value:g}" min="0" autocomplete="off">'
            f'<button type="button" data-step="0.5" aria-label="Más medio quintal">{icon("plus")}</button></div>')


def _photo(text: str) -> str:
    return (f'<label class="f">{text} <span class="muted small">(si puedes)</span></label><label class="photo">'
            f'{icon("camera")}<span>Tomar foto</span><input type="file" accept="image/*" capture="environment" '
            f'data-photo="photo"></label><input type="hidden" name="photo"><img class="preview" alt="" hidden>')


def weigh_page(ctx: Ctx) -> str:
    app, me = ctx.app, ctx.who
    tab = "sale" if ctx.query.get("ver") == "venta" else "delivery"
    tabs = (f'<div class="tabs"><a class="{"on" if tab == "delivery" else ""}" href="?ver=entrega">{icon("scale", "s")}'
            f'Entrega</a><a class="{"on" if tab == "sale" else ""}" href="?ver=venta">{icon("truck", "s")}Venta</a></div>')
    body = [tabs, _delivery_form(ctx) if tab == "delivery" else _sale_form(ctx)]
    return page("Pesar y entregar", f"{me['name']} · {short_date(app.today)}", "".join(body), script=SCRIPT).replace(
        "</style>", SCALE_CSS + "</style>", 1)


def _delivery_form(ctx: Ctx) -> str:
    app = ctx.app
    women = people.active(app.store, people.WOMAN)
    rows = "".join(f'<label class="who" data-name="{e(people.plain(w["name"]))}"><input type="radio" name="woman" '
                   f'value="{e(w["name"])}" required><span>{avatar(w["name"], w["id"])}{e(w["name"])}</span></label>'
                   for w in women)
    form = (f'<form onsubmit="return false" autocomplete="off"><label class="f" for="q">¿De quién es la cosecha?</label>'
            f'<input id="q" type="search" placeholder="Busca su nombre" data-filter=".picker .who">'
            f'<div class="picker">{rows or "<p class=empty>No hay socias registradas.</p>"}</div>'
            f'<label class="f">¿Qué entrega?</label><div class="seg">{_crops(app, "crop")}</div>'
            f'{_stepper("quintales", 1, "¿Cuántos quintales pesó?")}{_photo("Foto de la balanza o del recibo")}'
            f'<button class="btn ok submit" data-act="delivery">{icon("receipt")}Guardar entrega a su nombre</button>'
            '<p class="muted small">A ella le llega su recibo por WhatsApp.</p></form>')
    today = app.store.all("SELECT d.*, p.name FROM deliveries d JOIN people p ON p.id = d.owner_id "
                          "WHERE substr(d.at, 1, 10) = ? ORDER BY d.id DESC", app.today.isoformat())
    done = "".join(f'<li class="line"><span class="grow"><b>{e(d["name"])}</b><br><span class="muted small">Recibo '
                   f'#{d["id"]} · {e(d["crop"])}</span></span><span class="amount">{qq(d["quintales"])}</span></li>'
                   for d in today)
    return (card("Nueva entrega", "scale", form)
            + (card("Entregas de hoy", "receipt", f'<ul class="list">{done}</ul>') if done else ""))


def _sale_form(ctx: Ctx) -> str:
    app, me = ctx.app, ctx.who
    stock = _stock(app)
    floors = {c: harvest.floor(app, c) for c in app.cfg.crops}
    if people.has(me, people.MAN):
        seller = f'<p style="margin:0 0 4px">{icon("people", "s")} Vendes tú, <b>{e(me["name"])}</b>.</p>'
    else:
        men = "".join(f'<option value="{e(m["name"])}">{e(m["name"])}</option>'
                      for m in people.active(app.store, people.MAN))
        seller = (f'<label class="f" for="seller">¿Quién vendió?</label><select id="seller" name="seller" required>'
                  f'<option value="">Elige al socio</option>{men}</select>')
    buyers = "".join(f'<option value="{e(r["buyer"])}">' for r in app.store.all(
        "SELECT DISTINCT buyer FROM sales WHERE buyer != '' ORDER BY id DESC LIMIT 12"))
    have = " · ".join(f"{qq(v)} de {e(c)}" for c, v in stock.items())
    form = (f'<form onsubmit="return false" autocomplete="off" id="sale">{seller}'
            f'<p class="muted small" style="margin:4px 0 0">Por vender, a nombre de las socias: {have}.</p>'
            f'<label class="f">¿Qué vendió?</label><div class="seg">{_crops(app, "crop")}</div>'
            f'{_stepper("quintales", 1, "¿Cuántos quintales?")}'
            f'<label class="f" for="price">¿A cuánto el quintal? (dólares)</label>'
            f'<input id="price" name="price" inputmode="decimal" placeholder="Ejemplo: 120" required>'
            f'<p class="warn" id="low" hidden></p><div class="total"><span>Total</span><b id="total">$0.00</b></div>'
            f'<label class="f" for="buyer">¿A quién le vendió?</label><input id="buyer" name="buyer" list="buyers" '
            f'placeholder="Comprador"><datalist id="buyers">{buyers}</datalist>'
            f'{_photo("Foto del recibo del comprador")}'
            f'<button class="btn ok submit" data-act="sale">{icon("truck")}Registrar venta</button>'
            '<p class="muted small">Se reparte entre las socias, primero lo que entregaron antes. A cada una le '
            "preguntamos si le llegó su plata; con su «me llegó» se libera tu comisión.</p></form>"
            f'<script>var FLOORS={json.dumps(floors)};</script>')
    sales = app.store.all("SELECT s.*, p.name seller, (SELECT COUNT(DISTINCT owner_id) FROM sale_parts WHERE sale_id = "
                          "s.id) owners, (SELECT COUNT(DISTINCT owner_id) FROM sale_parts WHERE sale_id = s.id AND "
                          "status = 'paid') paid FROM sales s JOIN people p ON p.id = s.seller_id ORDER BY s.id DESC "
                          "LIMIT 8")
    recent = "".join(f'<li><div class="line"><span class="grow"><b>Venta #{s["id"]}</b> · {e(s["seller"])}<br>'
                     f'<span class="muted small">{short_date(date.fromisoformat(s["at"][:10]))} · {qq(s["quintales"])} '
                     f'de {e(s["crop"])} a {money(s["price"])}</span></span><span class="pill '
                     f'{"ok" if s["paid"] == s["owners"] else "wait"}">{s["paid"]} de {s["owners"]} confirmaron</span>'
                     f"</div></li>" for s in sales)
    return card("Registrar venta", "truck", form) + (card("Ventas", "coin", f'<ul class="list">{recent}</ul>')
                                                     if recent else "")


SCRIPT = """
document.addEventListener('input',function(ev){var f=ev.target.dataset&&ev.target.dataset.filter;if(f){
var w=ev.target.value.toLowerCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').trim();
document.querySelectorAll(f).forEach(function(l){l.hidden=w&&l.dataset.name.indexOf(w)<0})}sale()});
document.addEventListener('change',sale);document.addEventListener('swap',sale);
function sale(){var f=document.getElementById('sale');if(!f)return;var q=parseFloat((f.quintales.value||'0')
.replace(',','.'))||0,p=parseFloat((f.price.value||'0').replace(',','.'))||0,c=(f.querySelector('[name=crop]:checked')
||{}).value,low=FLOORS[c];document.getElementById('total').textContent='$'+(q*p).toFixed(2);var w=document
.getElementById('low');if(low&&p&&p<low){w.textContent='Ojo: está por debajo del precio mínimo ($'+low.toFixed(2)+
' el quintal). Le avisamos a la lideresa.';w.hidden=false}else w.hidden=true}
"""


def _number(text) -> float:
    try:
        return float(str(text or "").replace(",", ".").strip())
    except ValueError:
        raise ConfigError("Revisa el número: solo cifras, como 2.5.") from None


def weigh_act(ctx: Ctx, data: dict) -> str:
    app, me = ctx.app, ctx.who
    act = data.get("act")
    if act == "delivery":
        woman = str(data.get("woman") or "")
        if not woman:
            raise ConfigError("Elige a la socia dueña de la cosecha.")
        crop = harvest.crop_of(app, str(data.get("crop") or ""))
        photo = files.keep("entregas", str(data.get("photo") or ""))
        return harvest.delivery(app, me["id"], woman, crop, _number(data.get("quintales")), me["name"], photo=photo)
    if act == "sale":
        seller = me["name"] if people.has(me, people.MAN) else str(data.get("seller") or "")
        if not seller:
            raise ConfigError("Elige al socio que vendió.")
        price, quintales = _number(data.get("price")), _number(data.get("quintales"))
        if price <= 0 or quintales <= 0:
            raise ConfigError("Pon los quintales y el precio del quintal.")
        crop = harvest.crop_of(app, str(data.get("crop") or ""))
        evidence = files.keep("ventas", str(data.get("photo") or ""))
        return harvest.sale(app, me["id"], seller, crop, quintales, price, " ".join(str(data.get("buyer") or "").split()),
                            None, evidence)
    raise ConfigError("No entiendo qué guardar.")
