"""Stand-ins for what Comadre reaches, used only by the E2E (ported from Vinci's).

FakeWhatsApp stands in for Hermes' WhatsApp bridge (bridge.js, a Baileys client on localhost): Hermes adopts it as a
bridge already running, takes what people write from GET /messages and records every message it sends.

ScriptedLLM is an OpenAI-compatible chat-completions endpoint whose answers come from the test's script: it sees the
whole request, so it can pick a tool the request offers, and it records each request.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


class _Server:
    def __init__(self, handler_cls):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.httpd.owner = self
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep pytest output clean
        pass

    def _send(self, status: int, body: bytes, content_type="application/json; charset=utf-8", headers=None):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):  # the client went away (e.g. a stopped long poll)
            pass

    def _json(self, status: int, data, headers=None):
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), headers=headers)


class FakeWhatsApp(_Server):
    """Hermes' WhatsApp bridge (scripts/whatsapp-bridge/bridge.js), as the adapter sees it: GET /health and
    /messages, POST /send, /send-media, /typing, /read. Hermes adopts a running bridge whose scriptHash matches
    the bridge.js it would start (here a stand-in file, `script`), so no Node process or WhatsApp is involved."""

    BOT = "593990000000@s.whatsapp.net"

    def __init__(self, script: Path):
        super().__init__(_WhatsAppHandler)
        self.script = script
        self.inbox: list[dict] = []    # what Hermes picks up on its next GET /messages
        self.sent: list[dict] = []     # every POST: {"path", **payload}
        self.served: list[float] = []  # when Hermes polled /messages
        self.failing: set[str] = set()  # POST paths that answer 503 (a bridge that lost WhatsApp) until removed
        self.missing: set[str] = set()  # POST paths that answer 404 (a route this bridge does not have)
        self.members: dict[str, set[str]] = {}  # group → whoever wrote there, as /chat/<id> lists its participants
        self.lock = threading.Lock()
        self._ids = itertools.count(1)

    def script_hash(self) -> str:
        return hashlib.sha256(self.script.read_bytes()).hexdigest()[:16]

    def say(self, chat: str, sender: str, text: str, *, name: str = "", group: bool = False,
            mentions: list[str] | None = None, quote: str | None = None,
            quote_file: tuple[str, str, Path] | None = None) -> str:
        """A message someone writes: in a private chat (`chat` is the sender's JID) or a group (…@g.us); with
        `quote`, a reply to that text of a message Comadre's account sent; with `quote_file` (its id, its author, its
        cached path), a reply to someone's file, which bridge.js resolves from its download cache."""
        message_id = f"E2E{next(self._ids):06d}"
        quoted = ({"hasQuotedMessage": True, "quotedMessageId": f"BOT{next(self._ids):06d}", "quotedText": quote,
                   "quotedParticipant": self.BOT, "quotedRemoteJid": chat} if quote else {})
        if quote_file:
            quoted = {"hasQuotedMessage": True, "quotedMessageId": quote_file[0], "quotedText": "",
                      "quotedParticipant": quote_file[1], "quotedRemoteJid": chat,
                      "quotedMediaUrls": [str(quote_file[2])], "quotedMediaType": "document"}
        with self.lock:
            if group:
                self.members.setdefault(chat, set()).add(sender)
            self.inbox.append({"messageId": message_id, "chatId": chat, "senderId": sender,
                               "senderName": name or sender.split("@")[0], "chatName": name if not group else "Grupo",
                               "isGroup": group, "body": text, "hasMedia": False, "mediaType": "", "mediaUrls": [],
                               "mentionedIds": mentions or [], "botIds": [self.BOT], "timestamp": int(time.time()),
                               "fromMe": False, **quoted})
        return message_id

    def sticker(self, chat: str, sender: str, path: Path, *, name: str = "", group: bool = False,
                quote: str | None = None) -> str:
        """A sticker as bridge.js reports it: a .webp already in Hermes' image cache, often a reply to Comadre."""
        message_id = f"E2E{next(self._ids):06d}"
        quoted = ({"hasQuotedMessage": True, "quotedMessageId": f"BOT{next(self._ids):06d}", "quotedText": quote,
                   "quotedParticipant": self.BOT, "quotedRemoteJid": chat} if quote else {})
        with self.lock:
            self.inbox.append({"messageId": message_id, "chatId": chat, "senderId": sender,
                               "senderName": name or sender.split("@")[0], "chatName": name if not group else "Grupo",
                               "isGroup": group, "body": "[Sticker]", "hasMedia": True, "mediaType": "sticker",
                               "mime": "image/webp", "nativeType": "stickerMessage", "mediaUrls": [str(path)],
                               "mentionedIds": [], "botIds": [self.BOT], "timestamp": int(time.time()),
                               "fromMe": False, **quoted})
        return message_id

    def audio(self, chat: str, sender: str, path: Path, *, name: str = "", group: bool = False) -> str:
        """A voice note (.ogg) or an audio file (anything else) as bridge.js reports it: the file already saved in
        Hermes' audio cache, and its placeholder as the text."""
        kind = "ptt" if path.suffix == ".ogg" else "audio"
        message_id = f"E2E{next(self._ids):06d}"
        with self.lock:
            self.inbox.append({"messageId": message_id, "chatId": chat, "senderId": sender,
                               "senderName": name or sender.split("@")[0], "chatName": name if not group else "Grupo",
                               "isGroup": group, "body": f"[{kind} received]", "hasMedia": True, "mediaType": kind,
                               "mime": "audio/ogg; codecs=opus" if kind == "ptt" else "audio/mp4",
                               "nativeType": "pttMessage" if kind == "ptt" else "audioMessage",
                               "mediaUrls": [str(path)], "mentionedIds": [], "botIds": [self.BOT],
                               "timestamp": int(time.time()), "fromMe": False})
        return message_id

    def document(self, chat: str, sender: str, path: Path, caption: str, *, name: str = "", group: bool = False) -> str:
        """A file sent in a private chat or a group as bridge.js reports it: already in Hermes' document cache, named
        doc_<hex>_<its name>, with what the student wrote as its caption."""
        message_id = f"E2E{next(self._ids):06d}"
        with self.lock:
            if group:
                self.members.setdefault(chat, set()).add(sender)
            self.inbox.append({"messageId": message_id, "chatId": chat, "senderId": sender,
                               "senderName": name or sender.split("@")[0],
                               "chatName": "Grupo" if group else name, "isGroup": group,
                               "body": caption, "hasMedia": True, "mediaType": "document",
                               "mime": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                               "nativeType": "documentMessage", "mediaUrls": [str(path)], "mentionedIds": [],
                               "botIds": [self.BOT], "timestamp": int(time.time()), "fromMe": False})
        return message_id

    def vote(self, chat: str, sender: str, poll_id: str, option: str) -> None:
        """A vote on one of Comadre's polls, in private or in a group, as bridge.js reports it: the chosen option's text,
        quoting the poll, with no mention of Comadre. In a group its sender is the poll's author (Comadre, from the poll's
        key) and only the tally names the voter."""
        group = chat.endswith("@g.us")
        with self.lock:
            self.inbox.append({"messageId": f"{poll_id}:update:{next(self._ids)}", "chatId": chat,
                               "senderId": self.BOT if group else sender, "senderName": sender.split("@")[0],
                               "chatName": chat.split("@")[0], "isGroup": group,
                               "body": option, "hasMedia": False, "mediaType": "poll_update",
                               "nativeType": "pollUpdateMessage",
                               "nativeMetadata": {"pollUpdate": {"pollId": poll_id, "selectedOptions": [option],
                                                                 "aggregation": [{"name": option, "voters": [sender]}]}},
                               "mediaUrls": [], "mentionedIds": [],
                               "quotedMessageId": poll_id, "quotedParticipant": "", "quotedRemoteJid": chat,
                               "quotedText": "", "hasQuotedMessage": True, "botIds": [],
                               "timestamp": int(time.time()), "fromMe": False})

    def polls_to(self, chat: str, since: int = 0) -> list[dict]:
        with self.lock:
            return [m for m in self.sent[since:] if m.get("chatId") == chat and m["path"] == "send-poll"]

    def polled_since(self, mark: float) -> bool:
        with self.lock:
            return any(t >= mark for t in self.served)

    def messages_to(self, chat: str, since: int = 0) -> list[dict]:
        with self.lock:
            return [m for m in self.sent[since:] if m.get("chatId") == chat
                    and m["path"] in ("send", "send-media", "send-url-button")]

    def wait_for(self, predicate, timeout: float = 60):
        end = time.time() + timeout
        while time.time() < end:
            found = predicate(self)  # it reads through messages_to / polled_since, which take the lock
            if found:
                return found
            time.sleep(0.2)
        return None


class _WhatsAppHandler(_Quiet):
    def do_GET(self):
        bridge: FakeWhatsApp = self.server.owner
        path = urlsplit(self.path).path
        if path == "/health":
            return self._json(200, {"status": "connected", "scriptHash": bridge.script_hash(),
                                    "sendReadReceipts": False, "queueLength": len(bridge.inbox)})
        if path == "/messages":
            with bridge.lock:
                batch, bridge.inbox = bridge.inbox, []
                bridge.served.append(time.time())
            return self._json(200, batch)
        if path.startswith("/chat/"):
            chat = unquote(path[len("/chat/"):])
            with bridge.lock:
                inside = sorted(bridge.members.get(chat, set()) | {bridge.BOT})  # Comadre is a member too
            return self._json(200, {"name": chat.split("@")[0], "isGroup": chat.endswith("@g.us"), "participants": inside})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        bridge: FakeWhatsApp = self.server.owner
        length = int(self.headers.get("Content-Length", 0) or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            payload = {}
        path = urlsplit(self.path).path.strip("/")
        if path in bridge.failing:
            return self._json(503, {"error": "Not connected to WhatsApp"})
        if path in bridge.missing:
            return self._json(404, {"error": f"Cannot POST /{path}"})
        if path == "send-poll" and len(payload.get("options") or []) < 2:  # as WhatsApp refuses it
            return self._json(400, {"error": "at least two poll options are required"})
        if path == "send-url-button":  # read like any message; the button is its buttonText and url
            payload = {**payload, "message": payload.get("text", "")}
        with bridge.lock:
            message_id = f"OUT{len(bridge.sent) + 1:06d}"
            bridge.sent.append({"path": path, **payload, "messageId": message_id})
        return self._json(200, {"success": True, "messageId": message_id})


class ScriptedLLM(_Server):
    """script(request) -> {"content": str} or {"tool_calls": [(name, args), ...]}"""

    def __init__(self, script):
        super().__init__(_LLMHandler)
        self.script = script
        self.requests: list[dict] = []
        self.lock = threading.Lock()


class _LLMHandler(_Quiet):
    def do_GET(self):
        self._json(200, {"object": "list", "data": [{"id": "fake", "object": "model", "owned_by": "e2e"}]})

    def do_POST(self):
        llm: ScriptedLLM = self.server.owner
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._json(404, {"error": {"message": "not found"}})
        with llm.lock:
            llm.requests.append(req)
        try:
            answer = llm.script(req) or {"content": "ok"}
        except Exception as exc:  # a bug in the script shows up in the chat, not as a hang
            answer = {"content": f"[script error: {type(exc).__name__}: {exc}]"}
        calls = [{"id": f"call_{time.time_ns()}_{i}", "type": "function",
                  "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
                 for i, (name, args) in enumerate(answer.get("tool_calls") or [])]
        content = answer.get("content") if not calls else answer.get("content", "")
        finish = "tool_calls" if calls else "stop"
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
        created = int(time.time())
        if not req.get("stream"):
            message = {"role": "assistant", "content": content or ("" if calls else "ok")}
            if calls:
                message["tool_calls"] = calls
            return self._json(200, {"id": "cmpl", "object": "chat.completion", "created": created, "model": "fake",
                                    "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                                    "usage": usage})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def chunk(delta, finish_reason=None, **extra):
            data = {"id": "cmpl", "object": "chat.completion.chunk", "created": created, "model": "fake",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}], **extra}
            self.wfile.write(f"data: {json.dumps(data, ensure_ascii=False)}\n\n".encode())

        chunk({"role": "assistant", "content": content or ""})
        for i, call in enumerate(calls):
            chunk({"tool_calls": [{"index": i, **call}]})
        chunk({}, finish, usage=usage)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
