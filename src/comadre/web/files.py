"""Photos taken on a page: the browser shrinks them to a JPEG before sending, the server keeps them in the data folder."""

from __future__ import annotations

import base64
import binascii
import secrets

from comadre.config import ConfigError, data_dir

MAX_PHOTO = 2 * 1024 * 1024


def jpeg(data_url: str) -> bytes:
    _, _, encoded = (data_url or "").partition("base64,")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if not raw.startswith(b"\xff\xd8") or len(raw) > MAX_PHOTO:
        raise ConfigError("La foto no se pudo leer. Prueba tomarla otra vez.")
    return raw


def keep(folder: str, data_url: str) -> str:
    """Saves an evidence photo (a scale, a buyer's receipt); returns its path, or "" without a photo."""
    if not data_url:
        return ""
    raw = jpeg(data_url)
    target = data_dir() / "fotos" / folder
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{secrets.token_hex(8)}.jpg"
    path.write_bytes(raw)
    return str(path)
