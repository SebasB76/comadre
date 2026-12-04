"""`comadre remoto`: the live container from the operator's PC, through the panel's signed /agente/ routes.

    comadre remoto login https://<panel domain>     save the URL and AGENT_KEY (hidden prompt) in ~/.config/comadre/remote.env
    comadre remoto logs [name] [-n 200] [--raw]     a log's tail (no name: the list); numbers masked unless --raw
    comadre remoto run <command…>                   a shell command in the container, in /opt/data
    comadre remoto get <path> [local] | put <local> <path>
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import requests

from comadre.config import parse_env_file
from comadre.panel import HEADER, signature


def settings_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "comadre" / "remote.env"


def _settings() -> tuple[str, str]:
    path = settings_path()
    values = parse_env_file(path) if path.exists() else {}
    if not values.get("URL") or not values.get("KEY"):
        raise SystemExit(f"Sin acceso guardado en {path}: corre `comadre remoto login https://<dominio del panel>`.")
    return values["URL"].rstrip("/"), values["KEY"]


def call(method: str, route: str, params: dict | None = None, body: bytes = b"", timeout: float = 330):
    url, key = _settings()
    target = f"/agente/{route}" + (f"?{urlencode(params)}" if params else "")
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    headers = {HEADER: f"t={stamp},n={nonce},s={signature(key, stamp, nonce, method, target, body)}"}
    response = requests.request(method, url + target, data=body, headers=headers, timeout=timeout)
    if response.status_code == 404 and response.text.startswith("no encontrado"):
        raise SystemExit("404: la clave no sirve, el reloj de esta PC está desfasado, o el contenedor no tiene /agente/.")
    return response


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="comadre remoto")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("login")
    p.add_argument("url")
    p = sub.add_parser("logs")
    p.add_argument("name", nargs="?", default="")
    p.add_argument("-n", type=int, default=200)
    p.add_argument("--raw", action="store_true")
    p = sub.add_parser("run")
    p.add_argument("command", nargs=argparse.REMAINDER)
    p.add_argument("--timeout", type=int, default=300)
    p = sub.add_parser("get")
    p.add_argument("path")
    p.add_argument("local", nargs="?")
    p = sub.add_parser("put")
    p.add_argument("local")
    p.add_argument("path")
    args = parser.parse_args(argv)
    if args.cmd == "login":
        key = getpass.getpass("AGENT_KEY: ").strip()
        path = settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"URL={args.url.rstrip('/')}\nKEY={key}\n", encoding="utf-8")
        path.chmod(0o600)
        print(json.dumps(call("GET", "logs").json(), ensure_ascii=False))
        return 0
    if args.cmd == "logs":
        data = call("GET", "logs", {"name": args.name, "n": args.n, **({"raw": 1} if args.raw else {})}).json()
        print("\n".join(data.get("lines") or data.get("logs") or []))
        return 0
    if args.cmd == "run":
        data = call("POST", "run", {"timeout": args.timeout}, " ".join(args.command).encode()).json()
        sys.stdout.write(data.get("stdout", ""))
        sys.stderr.write(data.get("stderr", ""))
        return int(data.get("code", 1))
    if args.cmd == "get":
        response = call("GET", "get", {"path": args.path})
        if response.status_code != 200:
            print(response.text, file=sys.stderr)
            return 1
        Path(args.local or Path(args.path).name).write_bytes(response.content)
        return 0
    if args.cmd == "put":
        print(call("PUT", "put", {"path": args.path}, Path(args.local).read_bytes()).text)
        return 0
    return 1
