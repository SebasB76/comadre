"""End to end: Comadre on the real Hermes gateway, against a fake WhatsApp bridge and a scripted model, in a throwaway
HOME. Every step crosses the real entry point: a WhatsApp message or vote into the gateway, or `comadre reloj` as the
s6 service runs it.

1. `comadre hermes` twice: the default profile becomes Comadre (MCP tools, plugin, no profile routes); the second run
   changes nothing.
2. A number nobody registered says «hola»: the visitor's menu arrives without the model; «Quiero ser parte» tells
   the leader. When it asks Comadre to record something, the tool refuses.
3. The leader registers Juan by message: the tool runs as her (the plugin's `_actor`), Juan gets a welcome. Juan then
   tries to register someone: the tool refuses him.
4. The leader adds Sofía to the daycare through the model.
5. The clock at 19:00 sends Juan his shift for tomorrow as a poll; his vote confirms it without the model.
6. The caregiver says «hola»: her menu of buttons arrives, without the model. «Quién llegó» sends the arrivals poll;
   her vote checks Sofía in and her mother hears it. «Quién se va», then «Otra persona»: the mother and the leader get
   the alert.
7. The leader records María's 3 quintales (María gets her receipt); Juan reports the sale; María's «Me llegó» releases
   Juan's commission and the leader's share.
8. In a group, the leader's «Comadre, activa este grupo» makes it the community's; a stranger there gets nothing.
   Comadre hears every message there: chatter gets «[silencio]», which is never sent. Juan says in the group he cannot
   come tomorrow: the group gets a «¿Quién cubre?» poll and Pedro's tap there takes the shift. The leader announces a
   training: Comadre records it and announces it. At 6:45 the group gets the day's shifts.
9. Friday 18:00 the leader gets the summary and a poll; Saturday 08:00 the group gets it.
10. The panel answers its key and nothing else; /agente/ without a signature is a 404.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

from tests.e2e.fake_servers import FakeWhatsApp, ScriptedLLM
from tests.e2e.hermes_harness import bundled_locales, find_hermes

REPO = Path(__file__).resolve().parents[2]
BIN = REPO / ".venv" / "bin" / "comadre"
ARTIFACTS = REPO / "artifacts" / "e2e"
LEADER, JUAN, MARIA, CARER, COOK, STRANGER = (
    "593991110000", "593991230001", "593991230002", "593991230003", "593991230004", "593998887777")
GROUP = "120363000000000001@g.us"
NOW = "2026-12-03T10:00:00"  # a Thursday


def jid(phone: str) -> str:
    return f"{phone}@s.whatsapp.net"


def flatten(content) -> str:
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content or "")


RULES = [
    ("registra a juan vera", "add_person",
     {"name": "Juan Vera", "phone": "0991230001", "roles": "socio", "family": "Vera"}),
    ("registra a pedro", "add_person", {"name": "Pedro Mora", "phone": "0991230009", "roles": "socio", "family": "Mora"}),
    ("agrega a sofía", "add_child", {"name": "Sofía Vera", "family": "Vera", "pickups": ["Carmen Vera, abuela"]}),
    ("maría entregó", "record_delivery", {"woman": "María", "crop": "cacao", "quintales": 3, "weigher": "Juan"}),
    ("vendí 3 quintales", "report_sale",
     {"crop": "cacao", "quintales": 3, "price_per_quintal": 120, "buyer": "Comercial del Río"}),
    ("mañana no puedo ir", "cant_make_shift", {"day": "mañana"}),
    ("capacitación de heifer", "add_event",
     {"title": "Capacitación de Heifer", "starts_at": "2026-12-10T09:00", "place": "la casa comunal"}),
]


def script(req: dict) -> dict:
    messages = req.get("messages") or []
    last = messages[-1] if messages else {}
    if "resultados de un buscador" in flatten((messages or [{}])[0].get("content")):
        return {"content": json.dumps({"items": [
            {"i": 0, "titulo": "Taller de poda de cacao del MAG", "fecha": "2026-12-12", "lugar": "Casa comunal de Baba",
             "por_que": "Gratis, para productores de cacao de Baba.", "tipo": "capacitacion"},
            {"i": 2, "titulo": "Bono de Contingencia por las lluvias", "fecha": "", "lugar": "Baba",
             "por_que": "Las familias afectadas lo cobran hasta el 31 de diciembre.", "tipo": "bono"},
            {"i": 3, "titulo": "Feria del cacao de Vinces", "fecha": "2026-11-20", "lugar": "Vinces",
             "por_que": "Feria de cacao.", "tipo": "feria"}]})}
    if last.get("role") == "tool":
        result = re.sub(r"<[^>]+>", "", flatten(last.get("content")))
        lines = [x for x in result.splitlines() if x.strip() and not x.startswith("The following content")]
        return {"content": f"Listo. {' '.join(lines)[:400]}"}
    user = next((flatten(m.get("content")) for m in reversed(messages) if m.get("role") == "user"), "").lower()
    names = [t["function"]["name"] for t in req.get("tools") or []]
    if "buenos días a todos" in user:
        return {"content": "[silencio]"}
    for needle, tool, args in RULES:
        if needle in user:
            name = next(n for n in names if n.endswith(tool))
            return {"tool_calls": [(name, args)]}
    return {"content": "Te escucho."}


class Gateway:
    def __init__(self, hermes: str, env: dict, log: Path):
        self.hermes, self.env, self.log_path, self.proc = hermes, env, log, None

    def start(self) -> None:
        self.log = self.log_path.open("a", encoding="utf-8")
        self.proc = subprocess.Popen([self.hermes, "gateway", "run"], env=self.env, cwd=self.env["HOME"],
                                     stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
                                     start_new_session=True)

    def stop(self) -> None:
        if self.proc is None:
            return
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.proc.pid, sig)
                self.proc.wait(timeout=30)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
        self.log.close()

    def tail(self, n: int = 60) -> str:
        return "\n".join(self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])


def test_comadre(tmp_path: Path):
    hermes = find_hermes(tmp_path)
    if hermes is None:
        pytest.skip("Hermes Agent no está instalado en esta máquina")
    home, data = tmp_path / "home", tmp_path / "datos"
    root = home / ".hermes"
    stand_in = tmp_path / "whatsapp-bridge"
    (stand_in / "node_modules").mkdir(parents=True)
    (stand_in / "bridge.js").write_text("// E2E: el puente lo hace FakeWhatsApp\n")
    (stand_in / "package.json").write_text("{}\n")
    session = root / "platforms" / "whatsapp" / "session"
    session.mkdir(parents=True)
    (session / "creds.json").write_text(json.dumps({"me": {"id": f"{FakeWhatsApp.BOT.split('@')[0]}:7@s.whatsapp.net"}}))
    report: list[str] = []

    with FakeWhatsApp(stand_in / "bridge.js") as wa, ScriptedLLM(script) as llm:
        config = (REPO / "config.toml").read_text(encoding="utf-8")
        config += f'\n[test]\nwhatsapp_puente = "{wa.base}"\nwhatsapp_script = "{stand_in / "bridge.js"}"\n'
        config_file = tmp_path / "config.toml"
        config_file.write_text(config, encoding="utf-8")
        secrets = data / "secrets.env"
        data.mkdir()
        secrets.write_text(f"COMADRE_LIDERESA={LEADER}\nCOMADRE_LIDERESA_NOMBRE=Rosa Bajaña\nPANEL_KEY=clave-panel-e2e\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("COMADRE_", "HERMES_", "XDG_", "PYTEST_"))}
        env.update({"HOME": str(home), "COMADRE_DATA": str(data), "COMADRE_CONFIG": str(config_file),
                    "COMADRE_SECRETS": str(secrets), "COMADRE_HERMES_ROOT": str(root), "COMADRE_BRIDGE": wa.base,
                    "COMADRE_NOW": NOW, "COMADRE_TTS": "off", "COMADRE_PROVIDER": "fakellm", "COMADRE_MODEL": "fake",
                    "COMADRE_LLM_URL": f"{llm.base}/v1", "COMADRE_SCOUT_RESULTS": str(REPO / "tests" / "e2e" / "fixtures" / "scout.json"),
                    "HERMES_STATE_DB_GUARD_BYPASS": "1", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        if (Path.home() / ".hermes" / "tools").is_dir():
            env["HERMES_RUNTIME_DIR"] = str(Path.home() / ".hermes" / "tools")
        env["HERMES_BIN"] = hermes
        if locales := bundled_locales(hermes):
            env["HERMES_BUNDLED_LOCALES"] = locales

        def comadre(*args, now: str = NOW, stdin: str = "") -> str:
            proc = subprocess.run([str(BIN), *args], env={**env, "COMADRE_NOW": now}, capture_output=True, text=True,
                                  input=stdin, timeout=120)
            assert proc.returncode == 0, f"comadre {args}: {proc.stdout}\n{proc.stderr}"
            return proc.stdout

        def db(sql: str, *params):
            conn = sqlite3.connect(data / "comadre.db")
            try:
                return conn.execute(sql, params).fetchall()
            finally:
                conn.close()

        # 1. the profile, twice
        first = comadre("hermes")
        assert "config.yaml" in first and "plugin" in first, first
        assert "sin cambios" in comadre("hermes"), "la segunda vez no cambia nada"
        cfg = yaml.safe_load((root / "config.yaml").read_text())
        assert cfg["mcp_servers"]["comadre"]["args"] == ["mcp"] and "comadre" in cfg["plugins"]["enabled"]
        assert not cfg["gateway"].get("profile_routes") and cfg["gateway"]["multiplex_profiles"] is False
        assert "terminal" in cfg["agent"]["disabled_toolsets"] and "file" in cfg["agent"]["disabled_toolsets"]
        cfg["providers"] = {"fakellm": {"api": f"{llm.base}/v1", "api_key": "e2e", "discover_models": False,
                                        "models": ["fake"]}}
        cfg["model"]["context_length"] = 256_000
        cfg["stt"] = {"enabled": False, "language": "es"}
        (root / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
        assert db("SELECT name, roles FROM people") == [("Rosa Bajaña", "lideresa,socia")]
        report.append("`comadre hermes`: perfil listo; la lideresa quedó registrada desde secrets.env")

        gateway = Gateway(hermes, env, tmp_path / "gateway.log")
        mark = time.time()
        gateway.start()
        try:
            assert wa.wait_for(lambda b: b.polled_since(mark), 120), gateway.tail()

            def said(chat: str, since: int, needle: str, timeout: float = 90) -> str:
                found = wa.wait_for(lambda b: next((m for m in b.messages_to(chat, since)
                                                    if needle in (m.get("message") or "")), None), timeout)
                assert found, f"«{needle}» no llegó a {chat}:\n{json.dumps(wa.sent[since:], ensure_ascii=False)[-3000:]}\n{gateway.tail()}"
                report.append(f"→ {chat.split('@')[0][-4:]}: {found['message'][:200]}")
                return found["message"]

            def poll_to(chat: str, since: int, timeout: float = 60) -> dict:
                found = wa.wait_for(lambda b: (b.polls_to(chat, since) or [None])[-1], timeout)
                assert found, f"no llegó encuesta a {chat}\n{gateway.tail()}"
                report.append(f"→ {chat.split('@')[0][-4:]} [encuesta] {found['question']} / {' · '.join(found['options'])}")
                return found

            # 2. a visitor
            calls = len(llm.requests)
            n = len(wa.sent)
            wa.say(jid(STRANGER), jid(STRANGER), "Hola")
            visit = poll_to(jid(STRANGER), n)
            assert "🙋 Quiero ser parte" in visit["options"] and len(llm.requests) == calls, visit
            wa.vote(jid(STRANGER), jid(STRANGER), visit["messageId"], "🙋 Quiero ser parte")
            said(jid(STRANGER), n, "le avisé a la lideresa")
            said(jid(LEADER), n, f"+{STRANGER} quiere ser parte")
            n = len(wa.sent)
            wa.say(jid(STRANGER), jid(STRANGER), "registra a Pedro Mora como socio")
            said(jid(STRANGER), n, "no está registrado")
            assert db("SELECT COUNT(*) FROM people WHERE name = 'Pedro Mora'") == [(0,)]

            # 3. registering by message, as the leader; refused as Juan
            n = len(wa.sent)
            wa.say(jid(LEADER), jid(LEADER), "Registra a Juan Vera, socio, 0991230001, familia Vera", name="Rosa")
            said(jid(LEADER), n, "Registrada: Juan Vera")
            said(jid(JUAN), n, "Soy Comadre")
            prompts = json.dumps(llm.requests[calls:], ensure_ascii=False)
            assert "Hablas con Rosa Bajaña (lideresa, socia)" in prompts, "cada turno sabe quién escribe"
            n = len(wa.sent)
            wa.say(jid(JUAN), jid(JUAN), "registra a Pedro Mora como socio", name="Juan")
            said(jid(JUAN), n, "no puede hacer esto")
            assert db("SELECT COUNT(*) FROM people WHERE name = 'Pedro Mora'") == [(0,)]
            comadre("persona", "María Vera", "0991230002", "socia", "--familia", "Vera")
            comadre("persona", "Alexandra Quimí", "0991230003", "cuidadora")
            comadre("persona", "Rosario Pincay", "0991230004", "cocinera")
            comadre("persona", "Pedro Mora", "0991230009", "socio", "--familia", "Mora")

            # 4. a child, through the model
            n = len(wa.sent)
            wa.say(jid(LEADER), jid(LEADER), "Agrega a Sofía Vera a la guardería, la puede recoger su abuela Carmen")
            said(jid(LEADER), n, "Sofía Vera (familia Vera)")

            # 5. the clock: tomorrow's shift, confirmed by a vote
            n = len(wa.sent)
            assert "shift_reminder" in comadre("reloj", now="2026-12-03T19:00:30")
            poll = poll_to(jid(JUAN), n)
            assert poll["options"] == ["✅ Ahí estaré", "❌ No puedo"]
            calls = len(llm.requests)
            wa.vote(jid(JUAN), jid(JUAN), poll["messageId"], "✅ Ahí estaré")
            said(jid(JUAN), n, "Gracias, Juan")
            statuses = db("SELECT status FROM shifts WHERE day = '2026-12-04'")  # Juan, the only man, has all three
            assert sorted(statuses) == [("confirmed",), ("scheduled",), ("scheduled",)], statuses
            assert len(llm.requests) == calls, "un voto no pasa por el modelo"

            # 6. the daycare
            n = len(wa.sent)
            calls = len(llm.requests)
            wa.say(jid(CARER), jid(CARER), "Hola")
            menu = poll_to(jid(CARER), n)
            assert "🧸 Pasar lista" in menu["options"] and len(llm.requests) == calls, "el menú no pasa por el modelo"
            wa.vote(jid(CARER), jid(CARER), menu["messageId"], "✋ Quién llegó")
            poll = wa.wait_for(lambda b: next((p for p in b.polls_to(jid(CARER), n) if "Quién llegó" in p["question"]), None))
            assert poll, gateway.tail()
            wa.vote(jid(CARER), jid(CARER), poll["messageId"], "Sofía Vera (Vera)")
            said(jid(MARIA), n, "Sofía Vera llegó a la guardería")
            n = len(wa.sent)
            wa.vote(jid(CARER), jid(CARER), menu["messageId"], "👋 Quién se va")
            poll = wa.wait_for(lambda b: next((p for p in b.polls_to(jid(CARER), n) if "Quién se va" in p["question"]), None))
            assert poll, gateway.tail()
            wa.vote(jid(CARER), jid(CARER), poll["messageId"], "Sofía Vera (Vera)")
            pick = wa.wait_for(lambda b: next((p for p in b.polls_to(jid(CARER), n) if "se va con" in p["question"]), None))
            assert pick and "Carmen Vera (abuela)" in pick["options"] and pick["options"][-1] == "Otra persona", pick
            report.append(f"→ cuidadora [encuesta] {pick['question']} / {' · '.join(pick['options'])}")
            wa.vote(jid(CARER), jid(CARER), pick["messageId"], "Otra persona")
            said(jid(MARIA), n, "no está en su lista")
            said(jid(LEADER), n, "no está en su lista")

            # 7. harvest in her name
            n = len(wa.sent)
            wa.say(jid(LEADER), jid(LEADER), "María entregó 3 quintales de cacao, pesó Juan")
            said(jid(MARIA), n, "Recibo #1")
            said(jid(LEADER), n, "Recibo #1")
            n = len(wa.sent)
            wa.say(jid(JUAN), jid(JUAN), "vendí 3 quintales de cacao a 120 el quintal a Comercial del Río")
            said(jid(JUAN), n, "Venta #1")
            pay = wa.wait_for(lambda b: next((p for p in b.polls_to(jid(MARIA), n) if "Te llegó la plata" in p["question"]), None))
            assert pay and "$360.00" in pay["question"], pay
            report.append(f"→ María [encuesta] {pay['question']}")
            wa.vote(jid(MARIA), jid(MARIA), pay["messageId"], "✅ Me llegó")
            said(jid(JUAN), n, "Tu comisión por sus 3 qq: $3.00")
            said(jid(LEADER), n, "Tu parte de la comisión: $0.75")
            assert db("SELECT status FROM sale_parts") == [("paid",)]

            # 8. the community group
            n = len(wa.sent)
            wa.say(GROUP, jid(LEADER), "Comadre, activa este grupo", name="Rosa", group=True)
            said(GROUP, n, "Soy Comadre")
            calls = len(llm.requests)
            n = len(wa.sent)
            wa.say(GROUP, jid(STRANGER), "Buenos días a todos, soy la hija de Carmen", name="X", group=True)
            assert wa.wait_for(lambda b: len(llm.requests) > calls, 60), "Comadre escucha también a una visita"
            calls = len(llm.requests)
            wa.say(GROUP, jid(JUAN), "Buenos días a todos", name="Juan", group=True)
            assert wa.wait_for(lambda b: len(llm.requests) > calls, 60), "Comadre escucha el grupo sin mención"
            time.sleep(4)
            assert wa.messages_to(GROUP, n) == [], "«[silencio]» no se manda"
            report.append("Grupo: Comadre escucha todo; a la charla contesta «[silencio]», que no se manda")
            n = len(wa.sent)
            wa.say(GROUP, jid(JUAN), "Oigan, mañana no puedo ir al fogón", name="Juan", group=True)
            cover = wa.wait_for(lambda b: next((p for p in b.polls_to(GROUP, n) if "Quién cubre" in p["question"]), None))
            assert cover, f"{json.dumps(wa.sent[n:], ensure_ascii=False)[-2000:]}\n{gateway.tail()}"
            report.append(f"→ grupo [encuesta] {cover['question']} / {' · '.join(cover['options'])}")
            said(jid(LEADER), n, "Pregunté en el grupo")
            wa.vote(GROUP, jid("593991230009"), cover["messageId"], "🙋 Yo cubro")
            said(GROUP, n, "Pedro cubre")
            said(jid("593991230009"), n, "queda a tu nombre")
            assert not [m for m in wa.messages_to(GROUP, n) if "queda a tu nombre" in (m.get("message") or "")]
            assert db("SELECT p.name, o.name FROM shifts s JOIN people p ON p.id = s.person_id "
                      "JOIN people o ON o.id = s.original_id WHERE s.day = '2026-12-04'") == [("Pedro Mora", "Juan Vera")]
            n = len(wa.sent)
            wa.say(GROUP, jid(LEADER), "Comadre, el jueves 10 a las 9 hay capacitación de Heifer en la casa comunal",
                   name="Rosa", group=True)
            said(GROUP, n, "📣 Capacitación de Heifer")
            assert db("SELECT title, starts_at FROM events") == [("Capacitación de Heifer", "2026-12-10T09:00")]
            n = len(wa.sent)
            assert "group_morning" in comadre("reloj", now="2026-12-04T06:45:30")
            said(GROUP, n, "Buenos días")
            n = len(wa.sent)
            assert "scout" in comadre("reloj", now="2026-12-04T12:30:30")
            found = said(GROUP, n, "Hoy encontré 2 cosas")
            assert "Taller de poda de cacao del MAG* · sábado 12 dic" in found and "Bono de Contingencia" in found, found
            assert "Leioa" not in found and "Vinces" not in found, "lo de otro país y lo que ya pasó no salen"
            assert "nada nuevo" in comadre("buscar", now="2026-12-04T15:00:00"), "lo ya visto no se repite"

            # 9. the assembly
            n = len(wa.sent)
            assert "leader_preview" in comadre("reloj", now="2026-12-04T18:00:30")
            said(jid(LEADER), n, "Resumen de la semana")
            poll = poll_to(jid(LEADER), n)
            assert poll["options"] == ["✅ Sí, mándalo", "🚫 No lo mandes"]
            n = len(wa.sent)
            assert "assembly" in comadre("reloj", now="2026-12-05T08:00:30")
            summary = said(GROUP, n, "Resumen de la semana")
            assert "Cacao a nombre de socias: 3 qq" in summary and "Pagos confirmados por ellas: 1 de 1" in summary
            assert "Salieron con alguien fuera de su lista: Sofía Vera" in summary
            assert "assembly" not in comadre("reloj", now="2026-12-05T08:05:00"), "una vez por semana"
        finally:
            gateway.stop()

        # 10. the panel
        panel = subprocess.Popen([str(BIN), "panel", "--puerto", "0"], env=env, stdout=subprocess.PIPE, text=True)
        try:
            port = re.search(r":(\d+)", panel.stdout.readline())[1]
            base = f"http://127.0.0.1:{port}"
            page = urllib.request.urlopen(f"{base}/p/clave-panel-e2e").read().decode()
            assert "Fogón Común" in page and "Sofía Vera" in page and "fuera de su lista" in page
            for path in ("/p/otra-clave", "/agente/logs", "/"):
                with pytest.raises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(base + path)
                assert err.value.code == 404
        finally:
            panel.terminate()
        report.append("Panel: la página abre con su clave; sin clave o sin firma, 404")
        assert db("SELECT COUNT(*) FROM log")[0][0] > 10
        with pytest.raises(sqlite3.IntegrityError):
            db("DELETE FROM log")

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    (ARTIFACTS / "conversacion.md").write_text("# Comadre E2E\n\n" + "\n".join(f"- {line}" for line in report) + "\n",
                                               encoding="utf-8")
    shutil.rmtree(tmp_path / "home" / ".hermes" / "cache", ignore_errors=True)
