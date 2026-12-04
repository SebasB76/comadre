"""The summary as a voice note, for whoever reads with difficulty or missed the assembly (Edge TTS, no key).

COMADRE_TTS=off skips it (the E2E has no internet); a failure only costs the audio, never the text.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path

from comadre.config import data_dir

VOICE = "es-EC-AndreaNeural"
log = logging.getLogger(__name__)


def spoken(text: str) -> str:
    text = re.sub(r"[*_~`]", "", text)
    text = re.sub(r"\$\s?([\d.,]+)", r"\1 dólares", text)
    text = re.sub(r"(\d)\s?qq\b", r"\1 quintales", text)
    text = text.replace("#", "número ").replace("•", "").replace("–", " al ")
    text = re.sub(r"[^\w\s.,:;()¿?¡!%/-]", "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def speak(app, text: str, name: str) -> str | None:
    if os.environ.get("COMADRE_TTS") == "off":
        return None
    out = data_dir() / "audio" / f"{name}.mp3"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        import edge_tts
        asyncio.run(edge_tts.Communicate(spoken(text), VOICE).save(str(out)))
    except Exception as exc:
        log.warning("no pude hacer el audio %s: %s", name, exc)
        return None
    return str(out) if Path(out).stat().st_size else None
