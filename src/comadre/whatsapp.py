"""Comadre's messages out: text, polls and voice notes through Hermes' WhatsApp bridge (bridge.js on localhost).

WhatsApp has no buttons for a bot like this one, so a choice goes as a poll. Each poll is recorded with what each
option does (an action string, polls.py runs it) and who may answer it, so a vote never needs the model.

Demo people (numbers starting with DEMO_PREFIX, which no phone has) never reach the bridge: what they would get goes
to the `outbox` table, where the panel and `comadre simular` show it, and a demo poll gets a local id.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid

import requests

from comadre.config import bridge_url, now
from comadre.db import Store

DEMO_PREFIX = "5930000"
MAX_OPTIONS = 12  # WhatsApp's limit per poll
OPTION_CHARS = 100
QUESTION_CHARS = 255
LIMIT = 4000
TIMEOUT = (5, 30)

log = logging.getLogger(__name__)


class SendError(Exception):
    pass


def jid(phone: str) -> str:
    return phone if "@" in phone else f"{phone}@s.whatsapp.net"


def phone_of(user_id: str | None) -> str:
    """«593…@s.whatsapp.net» or «593…:12@s.whatsapp.net» → «593…»; a LID («…@lid») is no number."""
    user_id = str(user_id or "")
    return "" if user_id.endswith("@lid") else re.sub(r"[:@].*$", "", user_id)


def is_demo(chat: str) -> bool:
    """A demo person, or anyone while `comadre simular` lives past days (COMADRE_SIMULATE)."""
    return phone_of(chat).startswith(DEMO_PREFIX) or bool(os.environ.get("COMADRE_SIMULATE"))


class Messenger:
    def __init__(self, store: Store, cfg, bridge: str | None = None):
        self.store, self.cfg = store, cfg
        self.bridge = (bridge or bridge_url()).rstrip("/")

    def chat_of(self, to) -> str:
        """A person row, a phone or a chat id → the chat to write to; "grupo" is the community's group."""
        if to == "grupo":
            return self.store.setting("group")
        if hasattr(to, "keys"):
            return jid(to["phone"]) if to["phone"] else ""
        return jid(str(to))

    def text(self, to, text: str) -> None:
        chat = self.chat_of(to)
        if not chat:
            log.warning("sin chat para %s: no mando «%s»", to, text[:60])
            return
        if is_demo(chat):
            self._outbox(chat, "texto", text)
            return
        for start in range(0, len(text), LIMIT):
            self._post("send", {"chatId": chat, "message": text[start:start + LIMIT]})

    def poll(self, to, question: str, options: list[tuple[str, str]], *, kind: str, voters: list[int],
             multi: bool = False) -> str:
        """Sends a poll whose options run `options`' actions when voted; returns its id."""
        chat = self.chat_of(to)
        if not chat:
            return ""
        labeled: dict[str, str] = {}
        for label, action in options[:MAX_OPTIONS]:
            label = label.strip()[:OPTION_CHARS]
            while label in labeled:
                label = f"{label} ·"
            labeled[label] = action
        if len(labeled) == 1:  # WhatsApp refuses a poll with one option
            labeled["Ninguno"] = "noop"
        question = question[:QUESTION_CHARS]
        if is_demo(chat):
            poll_id = f"DEMO{uuid.uuid4().hex[:12]}"
            self._outbox(chat, "encuesta", f"{question}\n" + "\n".join(f"○ {label}" for label in labeled))
        else:
            payload = {"chatId": chat, "question": question, "options": list(labeled)}
            if multi:
                payload["selectableCount"] = len(labeled)
            poll_id = str(self._post("send-poll", payload).get("messageId") or "")
            if not poll_id:
                raise SendError("el puente de WhatsApp no devolvió el id de la encuesta")
        self.store.run("INSERT INTO polls (id, chat, kind, voters, options, multi, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       poll_id, chat, kind, json.dumps(voters), json.dumps(labeled, ensure_ascii=False), int(multi),
                       now(self.cfg).isoformat(timespec="seconds"))
        return poll_id

    def page(self, to, text: str, button: str, url: str | None) -> None:
        """`text` with a button that opens one of Comadre's pages inside WhatsApp (the bridge's /send-url-button);
        the link as text when the bridge lacks that route."""
        if not url:
            return self.text(to, text)
        chat = self.chat_of(to)
        if not chat:
            return None
        if is_demo(chat):
            return self._outbox(chat, "pagina", f"{text}\n[{button}] {url}")
        try:
            self._post("send-url-button", {"chatId": chat, "text": text[:LIMIT], "buttonText": button[:20], "url": url})
        except SendError as exc:
            if "404" not in str(exc):
                raise
            self.text(to, f"{text}\n\n{url}")
        return None

    def audio(self, to, path: str) -> None:
        chat = self.chat_of(to)
        if not chat:
            return
        if is_demo(chat):
            self._outbox(chat, "audio", path)
            return
        self._post("send-media", {"chatId": chat, "filePath": path, "mediaType": "audio"})

    def _outbox(self, chat: str, kind: str, text: str) -> None:
        self.store.run("INSERT INTO outbox (at, chat, kind, text) VALUES (?, ?, ?, ?)",
                       now(self.cfg).isoformat(timespec="seconds"), chat, kind, text)

    def _post(self, path: str, payload: dict) -> dict:
        try:
            response = requests.post(f"{self.bridge}/{path}", json=payload, timeout=TIMEOUT)
        except requests.RequestException as exc:
            raise SendError(f"el puente de WhatsApp no responde ({exc.__class__.__name__})") from None
        if response.status_code != 200:
            raise SendError(f"el puente de WhatsApp respondió {response.status_code}: {response.text[:200]}")
        return response.json() if response.content else {}
