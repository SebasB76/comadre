"""Cosecha a su Nombre: every quintal is recorded under the woman who grew it, the men sell, and nobody is paid a
commission on a woman's quintales until she says her money arrived.

delivery (her receipt, she confirms it) → sale by a man (split over the women's stock, oldest first; a price under
the floor alerts the leader) → each woman: «¿te llegó la plata?» → her yes releases the seller's and the leader's
commission on her quintales; a no is a dispute the leader settles in the assembly.
"""

from __future__ import annotations

from comadre import people, web
from comadre.app import App, money, qq, short_date
from comadre.config import ConfigError


def crop_of(app: App, text: str) -> str:
    wanted = people.plain(text)
    for crop in app.cfg.crops:
        if people.plain(crop).startswith(wanted[:4]):
            return crop
    raise ConfigError(f"«{text}» no es un cultivo de aquí ({', '.join(app.cfg.crops)}).")


def floor(app: App, crop: str) -> float | None:
    saved = app.store.setting(f"floor:{crop}")
    if saved:
        return float(saved)
    return app.cfg.floors.get(crop)


def set_floor(app: App, actor_id: int, crop_text: str, price: float) -> str:
    crop = crop_of(app, crop_text)
    app.store.set_setting(f"floor:{crop}", str(price))
    app.store.log(app.now, actor_id, "floor.set", crop=crop, price=price)
    return f"Precio mínimo de {crop}: {money(price)} el quintal. Una venta por debajo te llega como alerta."


def delivery(app: App, actor_id: int, woman_name: str, crop_text: str, quintales: float, weigher: str = "",
             photo: str = "") -> str:
    owner = people.find(app.store, woman_name, people.WOMAN)
    crop = crop_of(app, crop_text)
    if quintales <= 0:
        raise ConfigError("La cantidad tiene que ser mayor que cero.")
    delivery_id = app.store.run("INSERT INTO deliveries (owner_id, crop, quintales, weigher, at) VALUES (?, ?, ?, ?, ?)",
                                owner["id"], crop, quintales, weigher, app.now.isoformat(timespec="seconds"))
    if photo:
        app.store.run("INSERT INTO evidence (kind, ref_id, path, at, by_id) VALUES ('delivery', ?, ?, ?, ?)",
                      delivery_id, photo, app.now.isoformat(timespec="seconds"), actor_id)
    app.store.log(app.now, actor_id, "delivery", delivery=delivery_id, owner=owner["id"], crop=crop, qq=quintales,
                  weigher=weigher, photo=bool(photo))
    url = web.link(app, owner, "harvest")
    receipt = (f"🧾 *Recibo #{delivery_id}*\n{short_date(app.today)}: {qq(quintales)} de {crop} a tu nombre, "
               f"{owner['name']}." + (f"\nPesó: {weigher}." if weigher else "") +
               f"\nTienes {qq(stock(app, owner['id'], crop))} de {crop} por vender.")
    app.msg.page(owner, receipt, "Ver mi cosecha", url)
    app.msg.poll(owner, "¿Está bien el recibo?", [("✅ Está bien", f"delivery:ok:{delivery_id}"),
                                                  ("❌ No es así", f"delivery:wrong:{delivery_id}")],
                 kind="receipt", voters=[owner["id"]])
    return f"Recibo #{delivery_id}: {qq(quintales)} de {crop} a nombre de {owner['name']}. Ya se lo mandé."


def stock(app: App, owner_id: int, crop: str) -> float:
    return sum(remaining(app, d["id"]) for d in app.store.all(
        "SELECT id FROM deliveries WHERE owner_id = ? AND crop = ?", owner_id, crop))


def remaining(app: App, delivery_id: int) -> float:
    row = app.store.one("SELECT d.quintales - COALESCE((SELECT SUM(quintales) FROM sale_parts WHERE delivery_id = d.id), 0) r "
                        "FROM deliveries d WHERE d.id = ?", delivery_id)
    return round(row["r"], 3) if row else 0.0


def sale(app: App, actor_id: int, seller_name: str, crop_text: str, quintales: float, price: float, buyer: str = "",
         women: list[str] | None = None, evidence: str = "") -> str:
    seller = people.find(app.store, seller_name, people.MAN)
    crop = crop_of(app, crop_text)
    owners = [people.find(app.store, w, people.WOMAN)["id"] for w in women or []]
    lots = [d for d in app.store.all("SELECT * FROM deliveries WHERE crop = ? ORDER BY at, id", crop)
            if (not owners or d["owner_id"] in owners) and remaining(app, d["id"]) > 0]
    available = sum(remaining(app, d["id"]) for d in lots)
    if available + 1e-9 < quintales:
        raise ConfigError(f"Solo hay {qq(available)} de {crop} registrados"
                          f"{' de esas socias' if owners else ''} por vender, y la venta dice {qq(quintales)}. "
                          "Primero registra la entrega de cada socia.")
    low = floor(app, crop)
    below = low is not None and price < low
    sale_id = app.store.run("INSERT INTO sales (seller_id, crop, quintales, price, buyer, at, evidence, below_floor) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", seller["id"], crop, quintales, price, buyer,
                            app.now.isoformat(timespec="seconds"), evidence, int(below))
    left, parts = quintales, {}
    for lot in lots:
        if left <= 1e-9:
            break
        take = min(left, remaining(app, lot["id"]))
        app.store.run("INSERT INTO sale_parts (sale_id, delivery_id, owner_id, quintales, amount) VALUES (?, ?, ?, ?, ?)",
                      sale_id, lot["id"], lot["owner_id"], take, round(take * price, 2))
        parts[lot["owner_id"]] = parts.get(lot["owner_id"], 0) + take
        left -= take
    app.store.log(app.now, actor_id, "sale", sale=sale_id, seller=seller["id"], crop=crop, qq=quintales, price=price,
                  buyer=buyer, below_floor=below, evidence=bool(evidence))
    for owner_id, amount_qq in parts.items():
        owner = people.get(app.store, owner_id)
        amount = round(amount_qq * price, 2)
        _ask_paid(app, owner, sale_id, f"💰 {seller['name']} vendió {qq(amount_qq)} de tu {crop} a {money(price)} el "
                                       f"quintal{f' a {buyer}' if buyer else ''}: te toca {money(amount)}. "
                                       "¿Te llegó la plata?")
    lead = people.leader(app.store)
    if below and lead:
        app.msg.text(lead, f"⚠️ {seller['name']} vendió {qq(quintales)} de {crop} a {money(price)} el quintal, por "
                           f"debajo del mínimo ({money(low)}).")
    names = ", ".join(people.get(app.store, o)["name"] for o in parts)
    return (f"Venta #{sale_id}: {qq(quintales)} de {crop} a {money(price)} ({money(quintales * price)}), de {names}. "
            "Cada socia confirma si le llegó su plata; con su «me llegó» se libera la comisión de su parte."
            + (" ⚠️ El precio está por debajo del mínimo: ya le avisé a la lideresa." if below else ""))


def on_delivery(app: App, action: list[str], voter) -> str:
    verb, delivery_id = action[0], int(action[1])
    app.store.run("UPDATE deliveries SET receipt = ? WHERE id = ?", "ok" if verb == "ok" else "wrong", delivery_id)
    app.store.log(app.now, voter["id"], f"delivery.{verb}", delivery=delivery_id)
    if verb == "ok":
        return "Gracias. Tu recibo queda guardado."
    lead = people.leader(app.store)
    if lead:
        app.msg.text(lead, f"⚠️ {voter['name']} dice que el recibo #{delivery_id} no está bien. Revísenlo juntas.")
    return "Le avisé a la lideresa para que lo revisen juntas."


def on_part(app: App, action: list[str], voter) -> str | None:
    verb, sale_id, owner_id = action[0], int(action[1]), int(action[2])
    if voter["id"] != owner_id:
        return None
    before = app.store.one("SELECT status FROM sale_parts WHERE sale_id = ? AND owner_id = ?", sale_id, owner_id)
    status = "paid" if verb == "paid" else "disputed"
    app.store.run("UPDATE sale_parts SET status = ?, answered_at = ? WHERE sale_id = ? AND owner_id = ?",
                  status, app.now.isoformat(timespec="seconds"), sale_id, owner_id)
    app.store.log(app.now, voter["id"], f"payment.{status}", sale=sale_id)
    sold = app.store.one("SELECT s.*, p.name seller FROM sales s JOIN people p ON p.id = s.seller_id WHERE s.id = ?",
                         sale_id)
    if status == "disputed":
        text = (f"⚠️ {voter['name']} dice que no le llegó su plata de la venta #{sale_id} ({sold['crop']}, vendió "
                f"{sold['seller']}). La comisión de su parte queda retenida hasta que lo resuelvan.")
        for who in (people.leader(app.store), people.get(app.store, sold["seller_id"])):
            if who:
                app.msg.text(who, text)
        return "Le avisé a la lideresa y al vendedor. Nadie cobra comisión por tu parte hasta que se arregle."
    if before and before["status"] != "paid":
        _release(app, sale_id, owner_id, voter)
    return "¡Qué bueno! Queda anotado que la plata llegó a tus manos. 💪"


def commissions(app: App, sale_id: int | None = None) -> dict:
    """Commissions earned so far: only on the quintales whose owner confirmed her money arrived."""
    where, args = ("AND sp.sale_id = ?", [sale_id]) if sale_id else ("", [])
    paid = app.store.one(f"SELECT COALESCE(SUM(sp.quintales), 0) q FROM sale_parts sp WHERE sp.status = 'paid' {where}",
                         *args)["q"]
    return {"quintales": paid, "vendedor": round(paid * app.cfg.seller_commission, 2),
            "lideresa": round(paid * app.cfg.leader_commission, 2)}


def _release(app: App, sale_id: int, owner_id: int, owner) -> None:
    """One woman confirmed: the commission on her quintales is released to the seller and the leader."""
    part = app.store.one("SELECT SUM(quintales) q FROM sale_parts WHERE sale_id = ? AND owner_id = ?", sale_id, owner_id)
    sold = app.store.one("SELECT * FROM sales WHERE id = ?", sale_id)
    seller_cut = round(part["q"] * app.cfg.seller_commission, 2)
    leader_cut = round(part["q"] * app.cfg.leader_commission, 2)
    app.store.log(app.now, None, "commission.release", sale=sale_id, owner=owner_id, seller=seller_cut,
                  leader=leader_cut)
    seller = people.get(app.store, sold["seller_id"])
    pending = app.store.one("SELECT COUNT(DISTINCT owner_id) n FROM sale_parts WHERE sale_id = ? AND status != 'paid'",
                            sale_id)["n"]
    rest = f" Faltan {pending} por confirmar." if pending else " Ya confirmaron todas. 🙌"
    app.msg.text(seller, f"✅ {owner['name']} confirmó que le llegó su plata (venta #{sale_id}). Tu comisión por sus "
                         f"{qq(part['q'])}: {money(seller_cut)}.{rest}")
    lead = people.leader(app.store)
    if lead and not pending:
        total = commissions(app, sale_id)
        app.msg.text(lead, f"✅ Venta #{sale_id}: todas las socias confirmaron su plata. Tu parte de la comisión: "
                           f"{money(total['lideresa'])}.")


def resolve(app: App, actor_id: int, sale_id: int, woman_name: str, outcome: str) -> str:
    """The leader settles a dispute after talking it over: the money arrived after all, or it stays a claim."""
    owner = people.find(app.store, woman_name, people.WOMAN)
    part = app.store.one("SELECT * FROM sale_parts WHERE sale_id = ? AND owner_id = ?", sale_id, owner["id"])
    if part is None:
        raise ConfigError(f"{owner['name']} no tiene parte en la venta #{sale_id}.")
    paid = people.plain(outcome) in ("pagado", "paid", "llego", "resuelto", "si")
    app.store.run("UPDATE sale_parts SET status = ? WHERE sale_id = ? AND owner_id = ?",
                  "paid" if paid else "disputed", sale_id, owner["id"])
    app.store.log(app.now, actor_id, "payment.resolve", sale=sale_id, owner=owner["id"], paid=paid)
    if paid and part["status"] != "paid":
        _release(app, sale_id, owner["id"], owner)
    if paid:
        return f"Resuelto: {owner['name']} recibió su plata de la venta #{sale_id}."
    return f"La venta #{sale_id} sigue en reclamo para {owner['name']}."


def remind_unanswered(app: App) -> int:
    """A woman who has not answered «¿te llegó la plata?» in a day gets asked once more."""
    rows = app.store.all("SELECT sp.sale_id, sp.owner_id, SUM(sp.amount) amount, s.crop, p.name seller FROM sale_parts sp "
                         "JOIN sales s ON s.id = sp.sale_id JOIN people p ON p.id = s.seller_id "
                         "WHERE sp.status = 'pending' AND s.at <= ? GROUP BY sp.sale_id, sp.owner_id",
                         app.now.replace(hour=0, minute=0).isoformat())
    sent = 0
    for row in rows:
        if not app.store.fire_once("payment-reminder", f"{row['sale_id']}:{row['owner_id']}", app.now):
            continue
        _ask_again(app, row)
        sent += 1
    return sent


def _ask_paid(app: App, owner, sale_id: int, question: str) -> None:
    """«¿Te llegó la plata?» as a poll, and her page, where the same two buttons are."""
    app.msg.poll(owner, question, [("✅ Me llegó", f"part:paid:{sale_id}:{owner['id']}"),
                                   ("❌ No me llegó", f"part:disputed:{sale_id}:{owner['id']}")],
                 kind="payment", voters=[owner["id"]])
    url = web.link(app, owner, "harvest")
    if url:
        app.msg.page(owner, "🌱 Ahí está todo lo tuyo: lo que entregaste, lo vendido y tu plata.", "Ver mi cosecha", url)


def _ask_again(app: App, row) -> None:
    _ask_paid(app, people.get(app.store, row["owner_id"]), row["sale_id"],
              f"Todavía no me dices: ¿te llegaron los {money(row['amount'])} de tu {row['crop']} que vendió "
              f"{row['seller']}?")


def remind_one(app: App, actor_id: int, sale_id: int, owner_id: int) -> str:
    """The leader asks one woman again whether her money arrived."""
    row = app.store.one("SELECT sp.sale_id, sp.owner_id, SUM(sp.amount) amount, s.crop, p.name seller, o.name owner "
                        "FROM sale_parts sp JOIN sales s ON s.id = sp.sale_id JOIN people p ON p.id = s.seller_id "
                        "JOIN people o ON o.id = sp.owner_id WHERE sp.sale_id = ? AND sp.owner_id = ? "
                        "AND sp.status = 'pending' GROUP BY sp.sale_id, sp.owner_id", sale_id, owner_id)
    if row is None:
        raise ConfigError("Ella ya contestó.")
    _ask_again(app, row)
    app.store.log(app.now, actor_id, "payment.remind", sale=sale_id, owner=owner_id)
    return f"Le volví a preguntar a {row['owner']}."


def status_of(app: App, woman_name: str = "") -> dict:
    owner = people.find(app.store, woman_name, people.WOMAN) if woman_name else None
    where, args = ("WHERE d.owner_id = ?", [owner["id"]]) if owner else ("", [])
    delivered = app.store.all(f"SELECT d.owner_id, p.name, d.crop, SUM(d.quintales) qq FROM deliveries d "
                              f"JOIN people p ON p.id = d.owner_id {where} GROUP BY d.owner_id, d.crop", *args)
    out = []
    for row in delivered:
        sold = app.store.one("SELECT COALESCE(SUM(sp.quintales), 0) qq, COALESCE(SUM(CASE WHEN sp.status = 'paid' THEN sp.amount "
                             "END), 0) paid, COALESCE(SUM(CASE WHEN sp.status != 'paid' THEN sp.amount END), 0) waiting "
                             "FROM sale_parts sp JOIN sales s ON s.id = sp.sale_id WHERE sp.owner_id = ? AND s.crop = ?",
                             row["owner_id"], row["crop"])
        out.append({"socia": row["name"], "cultivo": row["crop"], "entregado_qq": row["qq"], "vendido_qq": sold["qq"],
                    "por_vender_qq": round(row["qq"] - sold["qq"], 3), "cobrado": sold["paid"],
                    "por_confirmar": sold["waiting"]})
    disputes = app.store.all("SELECT sp.sale_id, p.name, sp.amount FROM sale_parts sp JOIN people p ON p.id = sp.owner_id "
                             "WHERE sp.status = 'disputed'")
    return {"socias": out, "reclamos": [dict(d) for d in disputes]}
