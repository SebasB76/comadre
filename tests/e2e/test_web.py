"""End to end: the pages opened from WhatsApp links, through the real panel server (`comadre panel`), against a fake
WhatsApp bridge. Every action is an HTTP POST like the page's own, and each one is checked in the database and in
the WhatsApp messages it sends.

1. `comadre enlace` gives each person's signed link; a tampered token, someone else's view or a stranger's photo is a 404.
2. «Pesar y entregar»: a delivery in María's name (her receipt carries her link) and Juan's sale (her «¿Te llegó la
   plata?» poll is followed by her link).
3. «Mi cosecha»: her «Me llegó» releases Juan's and the leader's commission, as her poll vote does; a «No me llegó» is a
   dispute the leader resolves from the panel.
4. «Mi reloj de 24 horas»: women's and men's days, compared on the panel.
5. The panel: a shift done and one missed, a reminder poll, agreements closed and added.
6. The daycare: the 7:15 poll comes with the roll-call link; the mother's photo consent (her vote), a photo only the
   caregiver's link opens, a check-in and a pickup by someone off the list.
7. The assembly page: no woman's money on it, and the week's audio. The Friday preview carries both links.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

from tests.e2e.fake_servers import FakeWhatsApp

REPO = Path(__file__).resolve().parents[2]
BIN = REPO / ".venv" / "bin" / "comadre"
LEADER, MARIA, JUAN, CARER, COOK = "593991110000", "593991230002", "593991230001", "593991230003", "593991230004"
NOW = "2026-12-03T10:00:00"  # a Thursday
SITE = "http://comadre.test"
PHOTO = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"\0" * 64 + b"\xff\xd9").decode()


def jid(phone: str) -> str:
    return f"{phone}@s.whatsapp.net"


def test_web(tmp_path: Path):
    data = tmp_path / "datos"
    data.mkdir()
    secrets = data / "secrets.env"
    secrets.write_text(f"PANEL_KEY=clave-panel-web\nWEB_KEY=clave-web-e2e\nPANEL_URL={SITE}\n")
    script = tmp_path / "bridge.js"
    script.write_text("// E2E\n")

    with FakeWhatsApp(script) as wa:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("COMADRE_", "HERMES_", "PYTEST_"))}
        env.update({"HOME": str(tmp_path), "COMADRE_DATA": str(data), "COMADRE_CONFIG": str(REPO / "config.toml"),
                    "COMADRE_SECRETS": str(secrets), "COMADRE_BRIDGE": wa.base, "COMADRE_NOW": NOW,
                    "COMADRE_TTS": "off", "COMADRE_HERMES_ROOT": str(tmp_path / "hermes"), "PYTHONDONTWRITEBYTECODE": "1"})

        def comadre(*args, now: str = NOW, stdin: str = "") -> str:
            proc = subprocess.run([str(BIN), *args], env={**env, "COMADRE_NOW": now}, capture_output=True, text=True,
                                  input=stdin, timeout=120)
            assert proc.returncode == 0, f"comadre {args}: {proc.stdout}\n{proc.stderr}"
            return proc.stdout.strip()

        def db(sql: str, *params):
            conn = sqlite3.connect(data / "comadre.db")
            try:
                return conn.execute(sql, params).fetchall()
            finally:
                conn.close()

        def texts(phone: str, since: int) -> list[str]:
            return [(m.get("message") or "") + (f"\n[{m['buttonText']}] {m['url']}" if m.get("url") else "")
                    for m in wa.messages_to(jid(phone), since)]

        def said(phone: str, since: int, needle: str) -> str:
            found = next((t for t in texts(phone, since) if needle in t), None)
            assert found, f"«{needle}» no llegó a {phone}: {texts(phone, since)}"
            return found

        for name, phone, roles, family in (("Rosa Bajaña", LEADER, "lideresa,socia", "Bajaña"),
                                           ("María Vera", MARIA, "socia", "Vera"), ("Juan Vera", JUAN, "socio", "Vera"),
                                           ("Alexandra Quimí", CARER, "cuidadora", ""),
                                           ("Rosario Pincay", COOK, "cocinera", "")):
            comadre("persona", name, phone, roles, "--familia", family)
        subprocess.run([str(REPO / ".venv" / "bin" / "python"), "-c", """
from datetime import timedelta
from comadre import assembly, daycare, kitchen, people
from comadre.app import App
with App.open() as app:
    lead = people.leader(app.store)
    daycare.add_child(app, lead["id"], "Sofía Vera", "Vera", ["Carmen Vera, abuela"])
    kitchen.plan(app, app.today, 2)
    assembly.add_agreement(app, lead["id"], "Arreglar el techo de la cocina", "Juan Vera", app.today + timedelta(days=3))
    app.store.run("INSERT INTO finds (url, title, when_on, place, why, kind, source, found_at, kept) VALUES "
                  "(?, ?, ?, ?, ?, ?, ?, ?, 1)", "https://example.ec/taller-poda", "Taller de poda de cacao del MAG",
                  (app.today + timedelta(days=5)).isoformat(), "Casa comunal", "Gratis, para productores de cacao.",
                  "capacitacion", "Diario Los Ríos", app.now.isoformat())
"""], env=env, check=True)

        panel = subprocess.Popen([str(BIN), "panel", "--puerto", "0"], env=env, stdout=subprocess.PIPE, text=True)
        try:
            port = re.search(r":(\d+)", panel.stdout.readline())[1]
            base = f"http://127.0.0.1:{port}"

            def local(url: str) -> str:
                assert url.startswith(SITE + "/v/"), url
                return base + url[len(SITE):]

            links = {(view, who): local(comadre("enlace", view, *who.split())) for view, who in (
                ("cosecha", "María Vera"), ("reloj", "María Vera"), ("reloj", "Juan Vera"), ("panel", "Rosa Bajaña"),
                ("guarderia", "Alexandra Quimí"), ("pesar", "Juan Vera"), ("asamblea", ""), ("novedades", ""))}

            def get(url: str) -> tuple[int, str, bytes]:
                try:
                    with urllib.request.urlopen(url) as r:
                        return r.status, r.headers["Content-Type"], r.read()
                except urllib.error.HTTPError as err:
                    return err.code, err.headers["Content-Type"], err.read()

            def page(url: str) -> str:
                status, _, body = get(url)
                assert status == 200, (url, status)
                return body.decode()

            def post(url: str, data: dict, ok: bool = True) -> str:
                req = urllib.request.Request(url, json.dumps(data).encode(), {"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req) as r:
                        answer = json.loads(r.read())
                except urllib.error.HTTPError as err:
                    answer = json.loads(err.read())
                assert answer["ok"] is ok, (data.get("act"), answer)
                return answer["msg"]

            # 1. every view opens with its link, and only with it
            for (view, who), url in links.items():
                assert "<main" in page(url), (view, who)
            maria = links[("cosecha", "María Vera")]
            token = maria.split("/v/")[1].split("/")[0]
            forged = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
            for bad in (maria.replace(token, forged), maria.replace(token, "99." + token.split(".")[1]),
                        maria.replace("/cosecha", "/panel"), maria.replace("/cosecha", "/guarderia"),
                        maria.replace("/cosecha", "/pesar"), links[("asamblea", "")].replace("/asamblea", "/cosecha"),
                        links[("pesar", "Juan Vera")].replace("/pesar", "/cosecha"), f"{base}/v/nada/cosecha",
                        f"{base}/p/otra-clave", f"{base}/"):
                assert get(bad)[0] == 404, bad
            assert get(maria.replace("/cosecha", "/panel"))[0] == 404
            req = urllib.request.Request(maria.replace("/cosecha", "/panel"), b'{"act": "agreement_done", "agreement": 1}')
            try:
                urllib.request.urlopen(req)
                raise AssertionError("una socia no puede cerrar acuerdos")
            except urllib.error.HTTPError as err:
                assert err.code == 404
            assert db("SELECT status FROM agreements") == [("open",)]

            # 6a. the 7:15 arrivals poll comes with the roll-call link
            n = len(wa.sent)
            assert "daycare_arrivals" in comadre("reloj", now="2026-12-03T07:20:00")
            assert wa.polls_to(jid(CARER), n), "la encuesta de llegadas"
            assert "/guarderia" in said(CARER, n, "márcalos en la lista")

            # 2. a delivery and a sale from «Pesar y entregar»
            weigh = links[("pesar", "Juan Vera")]
            assert "María Vera" in page(weigh) and "Registrar venta" in page(weigh + "?ver=venta")
            n = len(wa.sent)
            assert "Recibo #1" in post(weigh, {"act": "delivery", "woman": "María Vera", "crop": "cacao",
                                               "quintales": "3", "photo": PHOTO})
            assert db("SELECT owner_id, crop, quintales, weigher FROM deliveries") == [(2, "cacao", 3.0, "Juan Vera")]
            (photo,), = db("SELECT path FROM evidence WHERE kind = 'delivery' AND ref_id = 1")
            assert Path(photo).read_bytes().startswith(b"\xff\xd8")
            receipt = said(MARIA, n, "Recibo #1")
            assert f"[Ver mi cosecha] {SITE}/v/" in receipt and receipt.endswith("/cosecha")
            post(weigh, {"act": "delivery", "woman": "", "crop": "cacao", "quintales": "1"}, ok=False)
            n = len(wa.sent)
            assert "Venta #1" in post(weigh, {"act": "sale", "crop": "cacao", "quintales": "3", "price": "120",
                                              "buyer": "Comercial del Río", "photo": PHOTO})
            (evidence,), = db("SELECT evidence FROM sales WHERE id = 1")
            assert Path(evidence).is_file()
            pay = next(p for p in wa.polls_to(jid(MARIA), n) if "Te llegó la plata" in p["question"])
            assert "$360.00" in pay["question"]
            said(MARIA, n, "[Ver mi cosecha] " + SITE)

            # 3. her answer from her page, like her vote
            mine = page(maria)
            assert "$360.00" in mine and "Me llegó" in mine and "Recibo #1" in mine
            post(maria, {"act": "paid", "sale": 99}, ok=False)
            n = len(wa.sent)
            post(maria, {"act": "paid", "sale": 1})
            assert db("SELECT status FROM sale_parts WHERE sale_id = 1") == [("paid",)]
            said(JUAN, n, "Tu comisión por sus 3 qq: $3.00")
            said(LEADER, n, "Tu parte de la comisión: $0.75")
            assert db("SELECT actor_id FROM log WHERE action = 'payment.paid'") == [(2,)]
            post(maria, {"act": "receipt_ok", "delivery": 1})
            assert db("SELECT receipt FROM deliveries WHERE id = 1") == [("ok",)]

            post(weigh, {"act": "delivery", "woman": "María Vera", "crop": "cacao", "quintales": "1.5"})
            post(weigh, {"act": "sale", "crop": "cacao", "quintales": "1.5", "price": "100", "buyer": "Otro"})
            leader_panel = links[("panel", "Rosa Bajaña")]
            n = len(wa.sent)
            post(leader_panel, {"act": "payment_remind", "sale": 2, "owner": 2})
            assert any("Todavía no me dices" in p["question"] for p in wa.polls_to(jid(MARIA), n))
            n = len(wa.sent)
            post(maria, {"act": "disputed", "sale": 2})
            assert db("SELECT status FROM sale_parts WHERE sale_id = 2") == [("disputed",)]
            said(LEADER, n, "no le llegó su plata de la venta #2")
            assert "dice que no le llegó" in page(leader_panel)
            n = len(wa.sent)
            assert "Resuelto" in post(leader_panel, {"act": "resolve", "sale": 2, "owner": 2})
            assert db("SELECT status FROM sale_parts WHERE sale_id = 2") == [("paid",)]
            said(JUAN, n, "Tu comisión por sus 1.5 qq: $1.50")

            # 4. the 24-hour clock
            woman = ["sleep"] * 7 + ["cook"] * 3 + ["care"] * 2 + ["farm"] * 4 + ["cook"] * 2 + ["home"] * 3 + \
                ["rest"] * 2 + ["sleep"]
            man = ["sleep"] * 6 + ["farm"] * 10 + ["paid"] * 2 + ["rest"] * 5 + ["sleep"]
            post(links[("reloj", "María Vera")], {"act": "save", "period": "antes", "hours": woman})
            post(links[("reloj", "Juan Vera")], {"act": "save", "period": "antes", "hours": man})
            post(links[("reloj", "Juan Vera")], {"act": "save", "period": "antes", "hours": man[:23]}, ok=False)
            assert db("SELECT person_id, period FROM day_clock ORDER BY person_id") == [(2, "antes"), (3, "antes")]
            assert "Mujeres y hombres, antes" in page(leader_panel)
            assert "Cocinar" in page(links[("reloj", "María Vera")] + "?periodo=antes")

            # 5. the leader's panel
            shifts = db("SELECT id, day, task, person_id FROM shifts WHERE day = '2026-12-03' ORDER BY task")
            post(leader_panel, {"act": "shift_done", "shift": shifts[0][0]})
            post(leader_panel, {"act": "shift_missed", "shift": shifts[1][0]})
            assert db("SELECT status FROM shifts WHERE id = ?", shifts[0][0]) == [("done",)]
            assert db("SELECT status FROM shifts WHERE id = ?", shifts[1][0]) == [("missed",)]
            tomorrow = db("SELECT id FROM shifts WHERE day = '2026-12-04' AND status = 'scheduled'")[0][0]
            n = len(wa.sent)
            post(leader_panel, {"act": "shift_remind", "shift": tomorrow})
            assert any("mañana te toca" in p["question"] for p in wa.polls_to(jid(JUAN), n))
            post(leader_panel, {"act": "agreement_done", "agreement": 1})
            post(leader_panel, {"act": "agreement_add", "text": "Comprar dos ollas", "owner": "Juan Vera",
                                "due": "2026-12-10"})
            assert db("SELECT text, status, due FROM agreements ORDER BY id") == [
                ("Arreglar el techo de la cocina", "done", "2026-12-06"), ("Comprar dos ollas", "open", "2026-12-10")]
            assert db("SELECT COUNT(*) FROM log WHERE actor_id = 1 AND action IN ('shift.done', 'shift.missed', "
                      "'shift.remind', 'agreement.done', 'agreement.add', 'payment.resolve', 'payment.remind')") == [(8,)]

            # 6b. the daycare roll call
            roll = links[("guarderia", "Alexandra Quimí")]
            assert "Sofía" in page(roll)
            n = len(wa.sent)
            post(roll, {"act": "consent"})
            consent = next(p for p in wa.polls_to(jid(MARIA), n) if "Das permiso" in p["question"])
            post(roll, {"act": "photo", "child": 1, "photo": PHOTO}, ok=False)
            answer = json.loads(comadre("voto", stdin=json.dumps({"encuesta": consent["messageId"],
                                                                  "opciones": ["✅ Sí, doy permiso"],
                                                                  "remitentes": [jid(MARIA)]})))
            assert "Gracias" in answer["respuestas"][0]
            post(roll, {"act": "photo", "child": 1, "photo": PHOTO})
            status, kind, body = get(roll.replace("/guarderia", "/foto/1"))
            assert status == 200 and kind == "image/jpeg" and body.startswith(b"\xff\xd8")
            assert get(maria.replace("/cosecha", "/foto/1"))[0] == 404
            assert get(links[("asamblea", "")].replace("/asamblea", "/foto/1"))[0] == 404
            assert "/foto/1?v=" in page(roll)
            n = len(wa.sent)
            post(roll, {"act": "in", "child": 1})
            assert db("SELECT arrived FROM attendance WHERE child_id = 1") == [("2026-12-03T10:00:00",)]
            said(MARIA, n, "Sofía Vera llegó a la guardería")
            post(roll, {"act": "out", "child": 1, "pickup": "other", "who": ""}, ok=False)
            n = len(wa.sent)
            post(roll, {"act": "out", "child": 1, "pickup": "other", "who": "Pedro Mora"})
            assert db("SELECT picked_by, authorized FROM attendance WHERE child_id = 1") == [("Pedro Mora", 0)]
            said(MARIA, n, "no está en su lista")
            said(LEADER, n, "no está en su lista")
            assert not wa.polls_to(jid(CARER), n), "la página no manda la encuesta de quién recoge"

            # 7. the assembly page, and the old panel link
            audio = data / "audio" / "resumen-2026-11-30.mp3"
            audio.parent.mkdir(parents=True)
            audio.write_bytes(b"ID3fake")
            week = page(links[("asamblea", "")])
            assert "Cosecha a su nombre" in week and "<audio" in week
            assert "$360" not in week and "María" not in week and "Salieron con alguien fuera de su lista" in week
            status, kind, body = get(links[("asamblea", "")].replace("/asamblea", "/audio"))
            assert status == 200 and kind == "audio/mpeg" and body == b"ID3fake"
            news = page(links[("novedades", "")])
            assert "Taller de poda de cacao del MAG" in news and "https://example.ec/taller-poda" in news, news[-800:]
            old = page(f"{base}/p/clave-panel-web")
            assert "Fogón Común" in old and "Sofía Vera" in old and "fuera de su lista" in old
            assert json.loads(page(f"{base}/p/clave-panel-web/datos.json"))["comunidad"] == "Fogón Común"
            post(f"{base}/p/clave-panel-web", {"act": "agreement_drop", "agreement": 2})
            assert db("SELECT status FROM agreements WHERE id = 2") == [("dropped",)]
        finally:
            panel.terminate()
            panel.wait(timeout=10)

        n = len(wa.sent)
        assert "leader_preview" in comadre("reloj", now="2026-12-04T18:00:30")
        assert f"[Abrir mi panel] {SITE}/v/1." in said(LEADER, n, "Tu panel, para revisar")
        assert said(LEADER, n, "La página de la asamblea").endswith("/asamblea")
