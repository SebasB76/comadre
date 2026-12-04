"""The member's own pages: «Mi cosecha» (a woman's deliveries, sales and money) and the «24-hour clock»."""

from __future__ import annotations

import json
from datetime import date

from comadre import harvest, metrics, people
from comadre.app import money, qq, short_date
from comadre.config import ConfigError
from comadre.web.ui import Ctx, card, e, icon, page, pill




def _day(at: str) -> str:
    return short_date(date.fromisoformat(at[:10]))


def _parts(app, owner_id: int) -> list:
    return app.store.all(
        "SELECT sp.sale_id, SUM(sp.quintales) q, SUM(sp.amount) amount, sp.status, s.crop, s.price, s.buyer, s.at, "
        "p.name seller FROM sale_parts sp JOIN sales s ON s.id = sp.sale_id JOIN people p ON p.id = s.seller_id "
        "WHERE sp.owner_id = ? GROUP BY sp.sale_id ORDER BY s.at DESC, sp.sale_id DESC", owner_id)


def _sale_line(part) -> str:
    buyer = f" a {e(part['buyer'])}" if part["buyer"] else ""
    return (f"<b>{e(part['seller'])}</b> vendió {qq(round(part['q'], 2))} de tu {e(part['crop'])}{buyer}, "
            f"a {money(part['price'])} el quintal · {_day(part['at'])}")


def harvest_page(ctx: Ctx) -> str:
    app, me = ctx.app, ctx.who
    parts = _parts(app, me["id"])
    deliveries = app.store.all("SELECT * FROM deliveries WHERE owner_id = ? ORDER BY at DESC, id DESC", me["id"])
    got = sum(p["amount"] for p in parts if p["status"] == "paid")
    waiting = sum(p["amount"] for p in parts if p["status"] == "pending")
    crops = sorted({d["crop"] for d in deliveries})
    left = {crop: harvest.stock(app, me["id"], crop) for crop in crops}
    sold = sum(p["q"] for p in parts)

    hero = (f'<div class="hero"><p>Plata que te llegó</p><div class="big">{money(got)}</div>'
            + (f'<p>Falta que te llegue: <b>{money(waiting)}</b></p>' if waiting else "") + "</div>")
    body = [hero]
    pending = [p for p in parts if p["status"] == "pending"]
    if pending:
        items = "".join(
            f'<li><p style="margin:0 0 6px">{_sale_line(p)}</p><div class="line"><span class="grow muted">Te toca</span>'
            f'<span class="amount">{money(p["amount"])}</span></div><div class="btns">'
            f'<button class="btn ok" data-act="paid" data-sale="{p["sale_id"]}">{icon("check")}Me llegó</button>'
            f'<button class="btn no" data-act="disputed" data-sale="{p["sale_id"]}">{icon("x")}No me llegó</button>'
            f"</div></li>" for p in pending)
        body.append(card("¿Te llegó la plata?", "coin", f'<ul class="list">{items}</ul>'))
    disputed = [p for p in parts if p["status"] == "disputed"]
    if disputed:
        items = "".join(
            f'<li><p style="margin:0 0 6px">{_sale_line(p)}</p><div class="line"><span class="grow">'
            f'{pill("bad", "Le avisaste a la lideresa", "alert")}</span><span class="amount">{money(p["amount"])}</span>'
            f'</div><button class="btn ok" style="margin-top:12px" data-act="paid" data-sale="{p["sale_id"]}">'
            f'{icon("check")}Ya me llegó</button></li>' for p in disputed)
        body.append(card("Plata que no te llegó", "alert", '<p class="muted small" style="margin-top:0">Mientras no te '
                         "llegue, nadie cobra comisión por tu parte.</p>" f'<ul class="list">{items}</ul>'))
    stock = "".join(f'<div class="stat"><b>{qq(v)}</b><span>de {e(c)} por vender</span></div>' for c, v in left.items())
    body.append(f'<div class="split">{stock}<div class="stat"><b>{qq(sold)}</b><span>ya vendidos</span></div></div>')
    paid = [p for p in parts if p["status"] == "paid"]
    if paid:
        items = "".join(f'<li><p style="margin:0 0 6px">{_sale_line(p)}</p><div class="line"><span class="grow">'
                        f'{pill("ok", "Te llegó", "check")}</span><span class="amount">{money(p["amount"])}</span></div>'
                        "</li>" for p in paid)
        body.append(card("Tus ventas", "truck", f'<ul class="list">{items}</ul>'))
    if deliveries:
        body.append(card("Tus recibos", "receipt", f'<ul class="list">{"".join(_receipt(d) for d in deliveries)}</ul>'))
    if not deliveries and not parts:
        body.append(card("Tu cosecha", "sprout", '<p class="empty">Todavía no hay entregas a tu nombre. Cuando entregues '
                         "tu cacao o tu maíz, aquí sale tu recibo.</p>"))
    body.append(f'<div class="nav" style="margin-top:14px"><a href="{ctx.href("reloj")}">{icon("clock")}Mi reloj de '
                f'24 horas</a><a href="{ctx.href("asamblea")}">{icon("people")}La semana de la comunidad</a></div>')
    return page("Mi cosecha", f"{me['name']} · a tu nombre", "".join(body))


def _receipt(d) -> str:
    state = {"ok": pill("ok", "Está bien", "check"), "wrong": pill("bad", "Avisaste que no", "alert")}.get(d["receipt"])
    if state is None:
        state = (f'<div class="btns"><button class="btn sm ok" data-act="receipt_ok" data-delivery="{d["id"]}">'
                 f'{icon("check", "s")}Está bien</button><button class="btn sm no" data-act="receipt_wrong" '
                 f'data-delivery="{d["id"]}">{icon("x", "s")}No es así</button></div>')
    weigher = f" · pesó {e(d['weigher'])}" if d["weigher"] else ""
    return (f'<li><div class="line"><span class="grow"><b>Recibo #{d["id"]}</b><br><span class="muted small">'
            f'{e(d["crop"]).capitalize()} · {_day(d["at"])}{weigher}</span></span><span class="amount">'
            f'{qq(d["quintales"])}</span></div>{state}</li>')


def harvest_act(ctx: Ctx, data: dict) -> str:
    app, me = ctx.app, ctx.who
    act = data.get("act")
    if act in ("paid", "disputed"):
        sale_id = int(data.get("sale") or 0)
        if not app.store.one("SELECT 1 FROM sale_parts WHERE sale_id = ? AND owner_id = ?", sale_id, me["id"]):
            raise ConfigError("Esa venta no es tuya.")
        return harvest.on_part(app, [act, str(sale_id), str(me["id"])], me) or "Anotado."
    if act in ("receipt_ok", "receipt_wrong"):
        delivery_id = int(data.get("delivery") or 0)
        if not app.store.one("SELECT 1 FROM deliveries WHERE id = ? AND owner_id = ?", delivery_id, me["id"]):
            raise ConfigError("Ese recibo no es tuyo.")
        return harvest.on_delivery(app, ["ok" if act == "receipt_ok" else "wrong", str(delivery_id)], me)
    raise ConfigError("No entiendo qué guardar.")


ACTIVITIES = [("sleep", "Dormir", "moon", "#3E4A7C"), ("cook", "Cocinar", "pot", "#B4502E"),
              ("care", "Cuidar niños", "heart", "#BD4F79"), ("farm", "Finca, cacao", "cacao", "#5B7E2F"),
              ("paid", "Trabajo pagado", "work", "#C58A12"), ("home", "Casa: lavar, limpiar", "home", "#2F7A82"),
              ("community", "Comunidad", "people", "#76458A"), ("rest", "Descanso", "rest", "#97806A")]
SECTIONS = [("Madrugada", "moon", 0), ("Mañana", "sun", 6), ("Tarde", "sun", 12), ("Noche", "moon", 18)]
PERIOD_WORDS = {"antes": "Antes del fogón", "despues": "Ahora, con el fogón"}

CLOCK_CSS = """
.acts{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.act{display:flex;align-items:center;gap:10px;min-height:58px;border:0;border-radius:16px;background:#fff;
padding:8px 12px;font:700 16px/1.15 var(--f);color:var(--ink);text-align:left;box-shadow:inset 0 0 0 2px var(--line)}
.act i{width:34px;height:34px;border-radius:11px;display:grid;place-items:center;flex:none;color:#fff}
.act i .i{width:22px;height:22px}
.act.on{box-shadow:inset 0 0 0 3px var(--ink);background:#FFF3DF}
.act small{display:block;font-weight:600;color:var(--soft);font-size:13px}
.hours{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:6px}
.hr{min-height:58px;border:0;border-radius:14px;background:#fff;box-shadow:inset 0 0 0 2px var(--line);
font:800 18px var(--f);color:var(--ink);display:flex;align-items:center;justify-content:center;gap:6px;
touch-action:manipulation}
.hr.set{color:#fff;box-shadow:none}.hr .i{width:20px;height:20px}
.sec{display:flex;align-items:center;gap:8px;margin:14px 0 8px;font-weight:800;color:var(--brown)}
.dial{display:block;margin:0 auto;width:100%;max-width:300px}
.save{position:sticky;bottom:10px;z-index:5;margin-top:16px;box-shadow:0 10px 24px -10px #55291F}
"""


def clock_page(ctx: Ctx) -> str:
    app, me = ctx.app, ctx.who
    period = metrics.period_of(ctx.query.get("periodo") or app.store.setting("survey_period", "antes"))
    hours = metrics.clock_of(app, me["id"], period)
    tabs = "".join(f'<a class="{"on" if p == period else ""}" href="?periodo={p}">{icon("calendar", "s")}'
                   f'{"Antes" if p == "antes" else "Después"}</a>' for p in metrics.PERIODS)
    acts = "".join(f'<button class="act{" on" if i == 0 else ""}" data-a="{a}" type="button"><i style="background:{c}">'
                   f'{icon(ic)}</i><span>{e(label)}</span></button>' for i, (a, label, ic, c) in enumerate(ACTIVITIES))
    grid = "".join(
        f'<div class="sec">{icon(ic, "s")}{name} <span class="muted small">{start}:00 a {start + 6}:00</span></div>'
        f'<div class="hours">' + "".join(f'<button class="hr" type="button" data-h="{h}">{h}:00</button>'
                                         for h in range(start, start + 6)) + "</div>"
        for name, ic, start in SECTIONS)
    saved = any(hours)
    body = [
        f'<div class="tabs">{tabs}</div>',
        card(PERIOD_WORDS[period], "clock",
             '<p style="margin-top:0">¿En qué se te va un día normal? <b>1.</b> Toca lo que haces. <b>2.</b> Toca las '
             'horas en que lo haces. Si te equivocas, toca la hora otra vez.</p>'
             '<svg class="dial" id="dial" viewBox="0 0 300 300" aria-label="Tu día en 24 horas"></svg>'
             '<ul class="legend" id="legend"></ul>'),
        card("1. ¿Qué haces?", "people", f'<div class="acts">{acts}</div>'),
        f'<section class="card"><h2>{icon("clock")}2. ¿A qué hora?</h2>{grid}</section>',
        f'<button class="btn save" id="save" type="button">{icon("check")}<span>Guardar mi día</span></button>',
        f'<p class="foot">{"Ya guardaste este reloj. Puedes cambiarlo cuando quieras." if saved else ""}</p>',
        _comparison(app, period, minimum=3),
    ]
    colors = {a: c for a, _, _, c in ACTIVITIES}
    names = {a: label for a, label, _, _ in ACTIVITIES}
    icons = {a: icon(ic) for a, _, ic, _ in ACTIVITIES}
    script = f"""
var H={json.dumps(hours)},C={json.dumps(colors)},N={json.dumps(names, ensure_ascii=False)},I={json.dumps(icons)},
P={json.dumps(period)},cur='sleep',dirty=false;
function arc(i){{var a0=(i/24)*2*Math.PI-Math.PI/2,a1=((i+1)/24)*2*Math.PI-Math.PI/2,R=140,r=78,
p=function(a,rad){{return (150+rad*Math.cos(a)).toFixed(1)+' '+(150+rad*Math.sin(a)).toFixed(1)}};
return 'M'+p(a0,R)+'A'+R+' '+R+' 0 0 1 '+p(a1,R)+'L'+p(a1,r)+'A'+r+' '+r+' 0 0 0 '+p(a0,r)+'Z'}}
function draw(){{var s='',n=0,count={{}};for(var i=0;i<24;i++){{var a=H[i];if(a){{n++;count[a]=(count[a]||0)+1}}
s+='<path d="'+arc(i)+'" data-h="'+i+'" fill="'+(a?C[a]:'#fff')+'" stroke="#E9D4B6" stroke-width="1.5"/>';
if(i%3==0){{var t=(i/24)*2*Math.PI-Math.PI/2;s+='<text x="'+(150+58*Math.cos(t)).toFixed(1)+'" y="'+
(156+58*Math.sin(t)).toFixed(1)+'" text-anchor="middle" font-size="14" font-weight="700" fill="#7B5C4F">'+i+'</text>'}}}}
s+='<text x="150" y="146" text-anchor="middle" font-size="30" font-weight="800" fill="#3A1E17">'+n+'</text>'+
'<text x="150" y="170" text-anchor="middle" font-size="14" fill="#7B5C4F">de 24 horas</text>';$('#dial').innerHTML=s;
document.querySelectorAll('.hr').forEach(function(b){{var a=H[+b.dataset.h];b.className='hr'+(a?' set':'');
b.style.background=a?C[a]:'';b.innerHTML=(a?I[a]:'')+b.dataset.h+':00';b.setAttribute('aria-label',
b.dataset.h+':00 '+(a?N[a]:'sin pintar'))}});var l='';for(var k in N)if(count[k])l+='<li><span class="dot" '+
'style="background:'+C[k]+'"></span>'+N[k]+'<b>'+count[k]+' h</b></li>';$('#legend').innerHTML=l;
$('#save span').textContent=n<24?'Guardar mi día ('+n+' de 24 horas)':'Guardar mi día'}}
document.addEventListener('click',function(ev){{var a=ev.target.closest('.act');if(a){{cur=a.dataset.a;
document.querySelectorAll('.act').forEach(function(x){{x.classList.toggle('on',x==a)}});return}}
var h=ev.target.closest('[data-h]');if(h){{var i=+h.dataset.h;H[i]=H[i]==cur?'':cur;dirty=true;draw();return}}
if(ev.target.closest('#save')){{var b=$('#save');send({{act:'save',period:P,hours:H}},b).then(function(j){{
if(j)dirty=false}})}}}});
window.addEventListener('beforeunload',function(ev){{if(dirty){{ev.preventDefault();ev.returnValue=''}}}});draw();
"""
    return page("Mi reloj de 24 horas", me["name"], "".join(body), script=script).replace(
        "</style>", CLOCK_CSS + "</style>", 1)


def _comparison(app, period: str, minimum: int = 1) -> str:
    """Women against men, average hours a day per activity: what the pilot wants to move."""
    result = metrics.clock_result(app, period)
    women, men = result["mujeres"], result["hombres"]
    if women["personas"] < minimum or men["personas"] < minimum:
        return ""

    def bar(hours: float, color: str, light: bool) -> str:
        return (f'<div class="b"><span style="width:{hours / 12 * 100:.1f}%;background:{color}'
                f'{";opacity:.45" if light else ""}"></span><em>{hours:g} h</em></div>')

    rows = "".join(f'<span>{e(label)}</span><div class="bars">{bar(women["horas"][a], color, False)}'
                   f'{bar(men["horas"][a], color, True)}</div>'
                   for a, label, _, color in ACTIVITIES if women["horas"][a] or men["horas"][a])
    return card(f"Mujeres y hombres, {'antes' if period == 'antes' else 'después'}", "chart",
                f'<p class="muted small" style="margin-top:0">Horas al día, en promedio. Arriba, la barra fuerte: '
                f'mujeres ({women["personas"]}). Abajo, la clara: hombres ({men["personas"]}).</p>'
                f'<div class="cmp">{rows}</div>')


def clock_act(ctx: Ctx, data: dict) -> str:
    if data.get("act") != "save":
        raise ConfigError("No entiendo qué guardar.")
    hours = data.get("hours")
    if isinstance(hours, str):
        hours = json.loads(hours)
    period = metrics.period_of(str(data.get("period") or "antes"))
    filled = metrics.clock_save(ctx.app, ctx.actor_id, ctx.who["id"], period, list(hours or []))
    return f"Guardado tu día ({filled}). ¡Gracias, {people.first_name(ctx.who)}!"

