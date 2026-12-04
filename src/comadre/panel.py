"""The leader's panel and the operator's remote access, one small HTTP server (`comadre panel`, port 8787).

- /p/<PANEL_KEY>: the leader's page, opened from WhatsApp: today's shifts and daycare, harvest waiting for the women's
  answer, agreements, the week's summary and the audit log. Without the key, every path is a 404.
- /agente/…: the operator's PC (`comadre remoto`) reads logs, runs a command, copies a file. Each request is signed with
  AGENT_KEY (HMAC over time, nonce, method, path and body), valid for two minutes and once.
"""

from __future__ import annotations

import hashlib
import hmac
import html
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


STATUS = {"done": ("✅", "cumplió"), "missed": ("❌", "faltó"), "confirmed": ("👍", "confirmó"),
          "declined": ("🔁", "buscando quién cubra"), "scheduled": ("⏳", "sin confirmar")}


def page(data: dict) -> str:
    e = html.escape

    def section(title: str, body: str) -> str:
        return f"<section><h2>{e(title)}</h2>{body}</section>"

    shifts = "".join(f"<li><span>{STATUS.get(s['status'], ('', ''))[0]}</span><b>{e(s['task'])}</b> {e(s['name'])}"
                     f"<small>{STATUS.get(s['status'], ('', s['status']))[1]}</small></li>" for s in data["turnos_hoy"])
    kids = "".join(
        f"<li><span>{'🟢' if k['arrived'] and not k['left_at'] else ('👋' if k['left_at'] else '⚪')}</span>"
        f"<b>{e(k['name'])}</b> {e(k['family'])}<small>"
        + (f"llegó {k['arrived'][11:16]}" if k["arrived"] else "no ha llegado")
        + (f" · salió {k['left_at'][11:16]} con {e(k['picked_by'] or '…')}" if k["left_at"] else "")
        + (" ⚠️ fuera de su lista" if k["authorized"] == 0 else "") + "</small></li>" for k in data["guarderia"])
    waiting = "".join(f"<li><span>⏳</span><b>{e(p['name'])}</b> {p['quintales']:g} qq de {e(p['crop'])}"
                      f"<small>${p['amount']:.2f} · venta #{p['sale_id']}</small></li>" for p in data["por_confirmar"])
    claims = "".join(f"<li><span>⚠️</span><b>{e(c['name'])}</b> no recibió ${c['amount']:.2f}"
                     f"<small>venta #{c['sale_id']}</small></li>" for c in data["cosecha"]["reclamos"])
    stock = "".join(f"<li><span>🌱</span><b>{e(s['socia'])}</b> {e(s['cultivo'])}: {s['por_vender_qq']:g} qq por vender"
                    f"<small>cobrado ${s['cobrado']:.2f}</small></li>" for s in data["cosecha"]["socias"])
    deals = "".join(f"<li><span>{'✅' if a['status'] == 'done' else '🤝'}</span><b>#{a['id']}</b> {e(a['text'])}"
                    f"<small>{e(a['owner'] or 'sin responsable')}{' · ' + e(a['due']) if a['due'] else ''}</small></li>"
                    for a in data["acuerdos"])
    log = "".join(f"<li><small>{e(r['at'][5:16].replace('T', ' '))}</small> <b>{e(r['quien'])}</b> "
                  f"{e(r['accion'])}</li>" for r in data["registro"])
    demo = "".join(f"<li><small>{e(o['at'][11:16])} → …{e(o['chat'].split('@')[0][-3:])}</small> "
                   f"{e(o['text'][:160])}</li>" for o in data["bandeja_demo"])
    h = data["horas"]
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Comadre · {e(data['comunidad'])}</title>
<style>
:root{{--bg:#fbf7f1;--card:#fff;--ink:#2b2420;--soft:#7a6d63;--line:#eadfd3;--accent:#c2562b;--ease-out:cubic-bezier(.2,.8,.2,1)}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}}
header{{padding:20px 16px 8px}}header h1{{margin:0;font-size:22px}}header p{{margin:4px 0 0;color:var(--soft)}}
.stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;padding:8px 16px}}
.stat{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:10px}}
.stat b{{display:block;font-size:22px;color:var(--accent)}}.stat span{{font-size:13px;color:var(--soft)}}
section{{background:var(--card);border:1px solid var(--line);border-radius:16px;margin:12px 16px;padding:14px}}
h2{{font-size:16px;margin:0 0 8px}}ul{{list-style:none;margin:0;padding:0}}
li{{padding:8px 0;border-top:1px solid var(--line);display:flex;flex-wrap:wrap;gap:6px;align-items:baseline}}
li:first-child{{border-top:0}}li small{{flex-basis:100%;color:var(--soft);font-size:13px;padding-left:28px}}
li span{{width:22px}}pre{{white-space:pre-wrap;font:14px/1.5 inherit;margin:0}}
.empty{{color:var(--soft)}}details summary{{cursor:pointer;color:var(--soft)}}
</style></head><body>
<header><h1>🔥 {e(data['comunidad'])}</h1><p>{e(data['lideresa'])} · {e(data['hoy'])}</p></header>
<div class="stats"><div class="stat"><b>{data['almuerzos_hoy']}</b><span>almuerzos hoy</span></div>
<div class="stat"><b>{sum(1 for k in data['guarderia'] if k['arrived'] and not k['left_at'])}</b><span>niños ahora</span></div>
<div class="stat"><b>{h['por_mujer']} h</b><span>recuperadas por mujer</span></div></div>
{section('Turnos de hoy', f'<ul>{shifts}</ul>' if shifts else '<p class="empty">Hoy no hay turnos.</p>')}
{section('Guardería', f'<ul>{kids}</ul>' if kids else '<p class="empty">Todavía no hay niños en la lista.</p>')}
{section('Cosecha a su nombre', (f'<ul>{claims}{waiting}{stock}</ul>') if claims or waiting or stock else '<p class="empty">Sin entregas todavía.</p>')}
{section('Acuerdos', f'<ul>{deals}</ul>' if deals else '<p class="empty">Sin acuerdos todavía.</p>')}
{section('Resumen de la semana', f'<pre>{e(data["resumen"])}</pre>')}
{section('Registro', f'<details><summary>Lo último que se anotó</summary><ul>{log}</ul></details>')}
{section('Mensajes de la demo', f'<ul>{demo}</ul>') if demo else ''}
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "comadre"

    def log_message(self, *args) -> None:
        pass

    def _send(self, status: int, body: bytes, kind: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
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
        key = load_secrets().get("PANEL_KEY", "")
        if url.path.startswith("/agente/"):
            return self._agent(b"")
        match = re.fullmatch(r"/p/([\w-]+)(/datos\.json)?", url.path)
        if not (key and match and hmac.compare_digest(match[1], key)):
            return self._send(404, b"no encontrado", "text/plain; charset=utf-8")
        with App.open() as app:
            data = snapshot(app)
        if match[2]:
            return self._json(data)
        self._send(200, page(data).encode(), "text/html; charset=utf-8")

    def do_POST(self) -> None:
        if not urlparse(self.path).path.startswith("/agente/"):
            return self._send(404, b"")
        self._agent(self._body())

    do_PUT = do_POST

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

