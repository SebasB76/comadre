"""The leader's panel, the people's pages and the operator's remote access, one small HTTP server (`comadre panel`,
port 8787).

- /p/<PANEL_KEY>: the leader's panel (web/leader.py), opened from WhatsApp; /p/<PANEL_KEY>/datos.json is its data.
- /v/<token>/…: each person's pages, signed links (web/). Without a valid key or token, every path is a 404.
- /agente/…: the operator's PC (`comadre remoto`) reads logs, runs a command, copies a file. Each request is signed with
  AGENT_KEY (HMAC over time, nonce, method, path and body), valid for two minutes and once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from comadre import assembly, daycare, harvest, kitchen, metrics, people
from comadre.app import App, short_date
from comadre.config import hermes_root, load_secrets, update_secrets
from comadre.web import server as web_server

HEADER = "X-Comadre-Agent"
SKEW = 120
RUN_TIMEOUT = 300
MAX_BODY = 64 * 1024 * 1024
PHONE = re.compile(r"\b\d{9,15}\b")
_nonces: dict[str, float] = {}
_lock = threading.Lock()


def link() -> str:
    secrets = load_secrets()
    key = secrets.get("PANEL_KEY") or os.environ.get("PANEL_KEY", "")
    base = os.environ.get("COMADRE_PANEL_URL") or secrets.get("PANEL_URL", "")
    return f"{base.rstrip('/')}/p/{key}" if key and base else ""


def new_key(name: str) -> str:
    key = secrets.token_urlsafe(24)
    update_secrets({name: key})
    return key


def signature(key: str, stamp: str, nonce: str, method: str, target: str, body: bytes) -> str:
    message = "\n".join((stamp, nonce, method.upper(), target, hashlib.sha256(body).hexdigest()))
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


def _authorized(headers, method: str, target: str, body: bytes) -> bool:
    key = load_secrets().get("AGENT_KEY", "")
    fields = dict(part.split("=", 1) for part in (headers.get(HEADER) or "").split(",") if "=" in part)
    stamp, nonce, given = fields.get("t", ""), fields.get("n", ""), fields.get("s", "")
    if not (key and stamp.isdigit() and 16 <= len(nonce) <= 64 and given):
        return False
    now = time.time()
    if abs(now - int(stamp)) > SKEW or not hmac.compare_digest(given, signature(key, stamp, nonce, method, target, body)):
        return False
    with _lock:
        for old, seen in list(_nonces.items()):
            if now - seen > 2 * SKEW:
                del _nonces[old]
        if nonce in _nonces:
            return False
        _nonces[nonce] = now
    return True


def snapshot(app: App) -> dict:
    today = app.today
    start, end = metrics.week_of(today)
    lead = people.leader(app.store)
    outbox = app.store.all("SELECT * FROM outbox ORDER BY id DESC LIMIT 30")
    log = app.store.all("SELECT l.*, p.name FROM log l LEFT JOIN people p ON p.id = l.actor_id ORDER BY l.id DESC LIMIT 40")
    return {
        "comunidad": app.cfg.name, "lideresa": lead["name"] if lead else "", "hoy": short_date(today),
        "ahora": app.now.isoformat(timespec="minutes"),
        "turnos_hoy": [dict(r) for r in kitchen.shifts_on(app, today)],
        "turnos_semana": kitchen.week_view(app, start),
        "almuerzos_hoy": app.store.one("SELECT COALESCE(SUM(portions), 0) n FROM lunches WHERE day = ?",
                                       today.isoformat())["n"],
        "guarderia": daycare.today_view(app),
        "cosecha": harvest.status_of(app),
        "por_confirmar": [dict(r) for r in app.store.all(
            "SELECT sp.sale_id, p.name, sp.quintales, sp.amount, s.crop FROM sale_parts sp JOIN people p "
            "ON p.id = sp.owner_id JOIN sales s ON s.id = sp.sale_id WHERE sp.status = 'pending' ORDER BY sp.id")],
        "acuerdos": [dict(r) for r in app.store.all(
            "SELECT a.*, p.name owner FROM agreements a LEFT JOIN people p ON p.id = a.owner_id ORDER BY "
            "a.status = 'open' DESC, a.id DESC LIMIT 30")],
        "horas": metrics.recovered(app, start, end),
        "resumen": assembly.summary(app),
        "personas": len(people.active(app.store)),
        "registro": [{"at": r["at"], "quien": r["name"] or "Comadre", "accion": r["action"],
                      "detalle": json.loads(r["details"])} for r in log],
        "bandeja_demo": [dict(r) for r in outbox],
        "semana": f"{short_date(start)} – {short_date(end)}",
        "manana": short_date(today + timedelta(days=1)),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "comadre"

    def log_message(self, *args) -> None:
        pass

    def _send(self, status: int, body: bytes, kind: str = "application/json; charset=utf-8",
              headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        headers = {"Cache-Control": "no-store", **(headers or {})}
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False, default=str).encode())

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if 0 < length <= MAX_BODY else b""

    def do_GET(self) -> None:
        url = urlparse(self.path)
        if url.path.startswith("/agente/"):
            return self._agent(b"")
        self._web(url, b"")

    def do_POST(self) -> None:
        url = urlparse(self.path)
        if url.path.startswith("/agente/"):
            return self._agent(self._body())
        self._web(url, self._body())

    do_PUT = do_POST

    def _web(self, url, body: bytes) -> None:
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        person = re.fullmatch(r"/v/([\w.-]+)((?:/[\w-]+)*)/?", url.path)
        panel = re.fullmatch(r"/p/([\w-]+)((?:/[\w.-]+)*)/?", url.path)
        if person:
            prefix, token, rest = f"/v/{person[1]}", person[1], person[2]
        elif panel:
            key = load_secrets().get("PANEL_KEY", "")
            if not (key and hmac.compare_digest(panel[1], key)):
                return self._send(404, b"no encontrado", "text/plain; charset=utf-8")
            prefix, token, rest = f"/p/{panel[1]}", None, panel[2] or "/panel"
            if rest == "/datos.json" and self.command == "GET":
                with App.open() as app:
                    return self._json(snapshot(app))
        if not (person or panel) or self.command not in ("GET", "POST"):
            return self._send(404, b"no encontrado", "text/plain; charset=utf-8")
        reply = web_server.handle(self.command, prefix, token, rest.strip("/").split("/") if rest else [], query, body)
        self._send(reply.status, reply.body, reply.kind, reply.headers)

    def _agent(self, body: bytes) -> None:
        if not _authorized(self.headers, self.command, self.path, body):
            return self._send(404, b"no encontrado", "text/plain; charset=utf-8")
        url = urlparse(self.path)
        route, query = url.path.removeprefix("/agente/").strip("/"), {k: v[-1] for k, v in parse_qs(url.query).items()}
        root = hermes_root()
        raw = query.get("raw") == "1"
        if (self.command, route) == ("GET", "logs"):
            logs = {p.name.removesuffix(".log"): p for p in sorted((root / "logs").glob("*.log"))}
            path = logs.get(query.get("name", ""))
            if path is None:
                return self._json({"logs": sorted(logs)})
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-int(query.get("n", 200)):]
            return self._json({"lines": lines if raw else [PHONE.sub(lambda m: f"…{m[0][-3:]}", x) for x in lines]})
        if (self.command, route) == ("POST", "run"):
            proc = subprocess.run(["bash", "-lc", body.decode()], cwd=root, capture_output=True, text=True,
                                  timeout=int(query.get("timeout", RUN_TIMEOUT)))
            return self._json({"code": proc.returncode, "stdout": proc.stdout[-200_000:],
                               "stderr": proc.stderr[-50_000:]})
        target = (root / query.get("path", "")).resolve()
        if not target.is_relative_to(root.resolve()):
            return self._json({"error": "fuera del volumen"}, 400)
        if (self.command, route) == ("GET", "get"):
            if not target.is_file():
                return self._json({"error": "no existe"}, 404)
            return self._send(200, target.read_bytes(), "application/octet-stream")
        if (self.command, route) == ("PUT", "put"):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
            return self._json({"ok": True, "bytes": len(body)})
        return self._json({"error": "ruta desconocida"}, 404)


def serve(host: str, port: int) -> None:
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"panel escuchando en http://{host}:{httpd.server_address[1]}", flush=True)
    httpd.serve_forever()

