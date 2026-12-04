"""{{MARKER}}

Comadre on WhatsApp, before Hermes sees a message (hook pre_gateway_dispatch). No model involved here.

- A number the leader never registered is a visitor: Comadre talks to them (what Comadre is, the community's totals,
  how to join) but her tools refuse to record anything or show anyone's data.
- A vote on one of Comadre's polls runs as the button it stands for (`comadre voto`), straight from the adapter: Hermes
  would otherwise join two quick votes into one text, or queue a vote behind a running turn for the model.
- «hola» or «menú» in private brings the menu poll for that person's role (`comadre comando menu`);
  an old «/resumen» still works for support. Hermes' own commands (/new, /stop) go on to Hermes.
- The community group: Comadre hears everything said there, as one more member. The leader's «activa este grupo»
  makes it the community's; any other group gets nothing. What goes on to the model starts with who wrote, checked by
  their number, and the model answers «[silencio]» when it has nothing to add: that answer is never sent.
- Whoever talks to Comadre with a voice note gets her answer as a voice note too (Hermes' voice_only mode).
- An audio file (not a voice note, which Hermes hears itself) is heard with the same local Whisper; a photo is noted
  as the sender's latest, for a sale's evidence (`comadre adjunto`).

It also tells Comadre's tools who is talking (pre_tool_call sets `_actor` from the gateway's session, so the model can
neither see it nor fake it) and puts who that is in each turn (pre_llm_call, `comadre contexto`).
"""

import asyncio
import json
import logging
import os
import re
import subprocess
import time
import unicodedata
import urllib.request
from datetime import datetime

logger = logging.getLogger("comadre")

BOT = "{{BOT}}"
ENV = json.loads('{{ENV}}')
BRIDGE = ENV.get("COMADRE_BRIDGE", "http://127.0.0.1:3000")
TOOL_PREFIXES = ("mcp__comadre__", "mcp_comadre_")
ACTOR_ARG = "_actor"
PRIVATE_IDLE, GROUP_IDLE = 4 * 3600, 2 * 3600
COMMAND_RE = re.compile(r"^/(ayuda|start|hola|resumen|turnos|ninos|niños|guarderia|llegadas|salidas|almuerzos|cosecha|"
                        r"panel|reloj)\b\s*(.*)$", re.S | re.I)
GROUP_ON_RE = re.compile(r"\bactiva(?:r|te)? (?:este|el) grupo\b")
GROUP_OFF_RE = re.compile(r"\bdesactiva(?:r|te)? (?:este|el) grupo\b")
GROUP_HEADER = "[{name} escribe en el grupo de la comunidad]"
GREETINGS = set(json.loads('{{GREETINGS}}'))
SILENCE_RE = re.compile(r"^\W*silencio\W*$", re.I)
FAILED = "⚠️ Algo falló de mi lado; inténtalo otra vez en un rato."
HERMES_NOTICE_RE = re.compile(
    r"\s*(?:💾\s|📬\s*No home channel|💡\s*First-time tip|[↪⏩⏳⚡]️?\s*(?:Redirected|Steered|Queued for|Interrupting|"
    r"Ejecución actual redirigida|Redirigido a la ejecución|En cola para el siguiente|Interrumpiendo la tarea))")
_HEARD = {}
_TASKS = set()
_VOTES = asyncio.Lock()


def register(ctx):
    ctx.register_hook("pre_gateway_dispatch", _dispatch)
    ctx.register_hook("pre_tool_call", _before_tool)
    ctx.register_hook("pre_llm_call", _turn_context)
    ctx.register_platform_handler("whatsapp", _wire)


async def _dispatch(event=None, gateway=None, session_store=None, **_):
    source = getattr(event, "source", None)
    if source is None or getattr(getattr(source, "platform", None), "value", None) != "whatsapp":
        return None
    try:
        return await _sort(event, source, gateway, session_store)
    except Exception:
        logger.exception("no pude ordenar un mensaje de WhatsApp")
        return _skip("error")


async def _sort(event, source, gateway, session_store):
    if _kind(event) == "poll_update":
        await _vote(event)
        return _skip("voto")
    if _kind(event) == "sticker":
        return _skip("sticker")
    senders = _senders(source)
    chat = str(getattr(source, "chat_id", "") or "")
    who = await _run("quien", *_flags(senders))
    visitor = not who.get("nombre")
    text = str(getattr(event, "text", "") or "").strip()
    reply_to = getattr(event, "message_id", None)
    group = chat.endswith("@g.us")
    _note_photo(event, senders)

    if group:
        plain = _plain(re.sub(r"@\S+", " ", text)).strip(" .!¡¿?")
        if "lideresa" in (who.get("roles") or "") and (GROUP_ON_RE.search(plain) or GROUP_OFF_RE.search(plain)):
            action = "desactivar" if GROUP_OFF_RE.search(plain) else "activar"
            await _answer(chat, await _run("grupo", action, chat, *_flags(senders)), reply_to)
            return _skip(f"grupo {action}")
        if chat != who.get("grupo"):
            return _skip("otro grupo")
        kind, audio = _audio(event)
        if kind:
            heard = await _hear(audio)
            if not heard:
                return _skip("audio que no se entendió")
            text = _with_transcript(text, heard) if kind == "audio" else text
    _voice_back(gateway, event, chat)
    if not group and _plain(text).strip(" .,!?¡¿") in GREETINGS:
        await _answer(chat, await _run("comando", "visita" if visitor else "menu", "", *_flags(senders)), reply_to)
        return _skip("menú")
    command = COMMAND_RE.match(re.sub(r"^@\S+\s+", "", text))
    if command:
        result = await _run("comando", command[1], command[2].strip(), *_flags(senders))
        await _answer(chat, result, reply_to)
        return _skip("atajo")
    if not text.startswith("/"):
        await _fresh_start(gateway, session_store, event, source, GROUP_IDLE if group else PRIVATE_IDLE)
    kind, audio = _audio(event)
    rewritten = text
    if kind == "audio" and not group:
        rewritten = _with_transcript(text, await _hear(audio))
    if group:
        name = who.get("nombre") or f"Una visita (+{_phone(senders)}, no registrada)"
        rewritten = f"{GROUP_HEADER.format(name=name)}\n{rewritten}"
    if rewritten != str(getattr(event, "text", "") or "").strip():
        return {"action": "rewrite", "text": rewritten}
    return None


def _voice_back(gateway, event, chat):
    """A voice note gets a voice note back, in that chat from then on (only to voice notes, never to text)."""
    if _kind(event) not in ("ptt", "audio") or gateway is None:
        return
    modes = getattr(gateway, "_voice_mode", None)
    if isinstance(modes, dict) and f"whatsapp:{chat}" not in modes:
        modes[f"whatsapp:{chat}"] = "voice_only"
    if not getattr(gateway, "_comadre_silent_voice", False) and hasattr(gateway, "_should_send_voice_reply"):
        should = gateway._should_send_voice_reply

        def unless_silent(event, response, *args, **kwargs):
            return not SILENCE_RE.match(str(response or "")) and should(event, response, *args, **kwargs)

        gateway._should_send_voice_reply = unless_silent
        gateway._comadre_silent_voice = True


def _phone(senders):
    """The phone number among a sender's ids (a LID is longer than any phone number)."""
    return next((s for s in senders if s.isdigit() and len(s) <= 13), senders[0] if senders else "")


def _skip(reason):
    return {"action": "skip", "reason": f"comadre: {reason}"}


def _kind(event):
    return (getattr(event, "raw_message", None) or {}).get("mediaType")


def _bare(user_id):
    return re.sub(r"[:@].*$", "", str(user_id or ""))


def _aliases(user_id):
    if not user_id:
        return set()
    try:  # a LID and the phone number it stands for, from the bridge's own mapping files
        from gateway.whatsapp_identity import expand_whatsapp_aliases
        return {_bare(a) for a in expand_whatsapp_aliases(str(user_id))}
    except Exception:
        return {_bare(user_id)}


def _senders(source):
    return sorted((_aliases(getattr(source, "user_id", None)) | _aliases(getattr(source, "user_id_alt", None))) - {""})


def _flags(senders):
    return [arg for s in senders for arg in ("--remitente", s)]


def _plain(text):
    return unicodedata.normalize("NFKD", str(text).lower()).encode("ascii", "ignore").decode()


async def _vote(event):
    """The bridge names the option(s) now ticked; in a group the voter is only in the tally."""
    native = (getattr(event, "metadata", None) or {}).get("whatsapp_native") or {}
    update = native.get("pollUpdate") or {}
    chosen = list(update.get("selectedOptions") or [])
    if not chosen and getattr(event, "text", ""):
        chosen = [str(event.text)]
    source = event.source
    chat = str(getattr(source, "chat_id", "") or "")
    poll = getattr(event, "reply_to_message_id", None) or update.get("pollId")
    if not poll:
        return
    if chat.endswith("@g.us"):  # WhatsApp names who ticked each option; Comadre runs each (option, person) once
        votes = [[option.get("name"), sorted(_aliases(str(v)))] for option in update.get("aggregation") or []
                 for v in option.get("voters") or [] if option.get("name")]
        payload = {"encuesta": poll, "votos": votes}
    else:
        payload = {"encuesta": poll, "opciones": chosen, "remitentes": _senders(source)}
    async with _VOTES:  # in the order they came
        result = await _run("voto", stdin=json.dumps(payload))
    for reply in result.get("respuestas") or []:
        await asyncio.to_thread(_deliver, chat, {"respuesta": reply}, None)


def _audio(event):
    kind = (getattr(event, "raw_message", None) or {}).get("mediaType")
    urls = getattr(event, "media_urls", None) or []
    return (kind, str(urls[0])) if kind in ("ptt", "audio") and urls else (None, None)


async def _hear(path):
    if path not in _HEARD:
        from tools.transcription_tools import transcribe_audio
        result = await asyncio.to_thread(transcribe_audio, path, None, "gateway")
        heard = str(result.get("transcript") or "").strip() if result.get("success") else ""
        _HEARD.clear()
        _HEARD[path] = heard or None
    return _HEARD[path]


def _with_transcript(text, heard):
    if not heard:
        return text
    caption = "" if text.strip() in ("[audio received]", "[ptt received]") else text.strip()
    return f'"{heard}"' + (f"\n\n{caption}" if caption else "")


def _note_photo(event, senders):
    if _kind(event) != "image":
        return
    for path in getattr(event, "media_urls", None) or []:
        subprocess.run([BOT, "adjunto", os.path.realpath(str(path)), *_flags(senders)], env=_env(),
                       capture_output=True, timeout=20)


async def _fresh_start(gateway, session_store, event, source, idle):
    """A chat idle for `idle` seconds starts over (Hermes keeps a conversation's rules as they were when it began)."""
    try:
        key = gateway._session_key_for_source(source)
        entry = session_store.lookup_by_session_key(key) if key else None
    except Exception:
        return
    updated = getattr(entry, "updated_at", None)
    if updated is None or (datetime.now(updated.tzinfo) - updated).total_seconds() < idle:
        return
    try:
        import dataclasses
        await gateway._handle_reset_command(dataclasses.replace(event, text="/new"))
    except Exception:
        logger.exception("no pude empezar de nuevo la conversación")


def _env():
    drop = ("PYTHONPATH", "PYTHONHOME")
    return {**{k: v for k, v in os.environ.items() if k not in drop}, **ENV}


async def _run(*args, stdin=None):
    proc = await asyncio.create_subprocess_exec(
        BOT, *args, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=_env())
    out, err = await asyncio.wait_for(proc.communicate(stdin.encode() if stdin is not None else None), timeout=120)
    if proc.returncode != 0:
        lines = err.decode(errors="replace").strip().splitlines()
        logger.error("comadre %s: %s", args[0], lines[-1] if lines else proc.returncode)
        last = lines[-1] if lines else ""
        return {"respuesta": last.removeprefix("Comadre: ") if last.startswith("Comadre: ") else FAILED}
    try:
        return json.loads(out.decode().strip().splitlines()[-1] or "{}")
    except (ValueError, IndexError):
        return {}


async def _answer(chat, result, reply_to):
    await asyncio.to_thread(_deliver, chat, result, reply_to)


def _deliver(chat, result, reply_to):
    text, button = (result or {}).get("respuesta"), (result or {}).get("button")
    if not text and not button:
        return
    reply = {"replyTo": reply_to} if reply_to else {}
    if button and button.get("url"):
        try:  # the page opens inside WhatsApp from the button
            return _post("send-url-button", {"chatId": chat, "text": text or button["text"],
                                             "buttonText": button.get("text", "Abrir"), "url": button["url"], **reply})
        except Exception:
            text = f"{text}\n\n{button['url']}"
    _post("send", {"chatId": chat, "message": text, **reply})


def _post(path, payload):
    request = urllib.request.Request(f"{BRIDGE}/{path}", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()


def _session_senders():
    from gateway.session_context import get_session_env
    if get_session_env("HERMES_SESSION_PLATFORM", "") != "whatsapp":
        return [], ""
    ids = [get_session_env(k, "") for k in ("HERMES_SESSION_USER_ID", "HERMES_SESSION_USER_ID_ALT")]
    return sorted(set().union(*(_aliases(i) for i in ids if i)) - {""}), get_session_env("HERMES_SESSION_CHAT_TYPE", "")


def _before_tool(tool_name="", args=None, **_):
    if not str(tool_name).startswith(TOOL_PREFIXES):
        return None
    try:
        senders, _ = _session_senders()
    except Exception as exc:  # unknown caller: the tools refuse an empty actor
        logger.error("no supe quién llama a %s: %s", tool_name, exc)
        senders = []
    return {"action": "modify", "args": {ACTOR_ARG: "|".join(senders)}}


def _turn_context(user_message=None, **_):
    try:
        senders, chat_type = _session_senders()
        if not senders:
            return None
        proc = subprocess.run([BOT, "contexto", "--tipo", chat_type or "dm", *_flags(senders)], capture_output=True,
                              text=True, timeout=10, env=_env())
        text = json.loads(proc.stdout.strip().splitlines()[-1] or "{}").get("contexto")
        return {"context": text} if text else None
    except Exception as exc:
        logger.warning("contexto del turno: %s", exc)
        return None


# -- the adapter: votes before Hermes, bubbles joined patiently, operator notices dropped ---------------------------

def _wire(_native, adapter):
    _wire_votes(adapter)
    _wire_burst(adapter)
    _quiet(adapter)


def _wire_votes(adapter):
    if getattr(adapter, "_comadre_votes", False):
        return
    enqueue, handle = adapter._enqueue_text_event, adapter.handle_message

    def enqueue_text(event):
        if _kind(event) == "poll_update":
            _spawn(_vote(event))
        else:
            enqueue(event)

    async def handle_message(event):
        if _kind(event) == "poll_update":
            _spawn(_vote(event))
        else:
            await handle(event)

    adapter._enqueue_text_event, adapter.handle_message = enqueue_text, handle_message
    adapter._comadre_votes = True


def _spawn(coro):
    async def guarded():
        try:
            await coro
        except Exception:
            logger.exception("no pude contar un voto")
    task = asyncio.ensure_future(guarded())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def _wire_burst(adapter):
    """People split one message over several bubbles («María entregó» · «3 quintales»): wait a little longer than
    Hermes' 0.3 s when the last bubble ends mid-phrase, never more than 20 s from the first."""
    if getattr(adapter, "_comadre_burst", False):
        return
    default = adapter._text_batch_delay_for

    def delay_for(pending):
        if pending is None:
            return default(pending)
        now = time.monotonic()
        first = getattr(pending, "_comadre_first", None) or now
        pending._comadre_first = first
        text = (pending.text or "").strip()
        wait = 0.3 if re.search(r"[.!?]$", text) else (3.0 if re.search(r"(?:[,:;]|\b(?:de|y|a|con|en|que))$", _plain(text)) else 1.0)
        return max(0.0, min(wait, first + 20 - now))

    adapter._text_batch_delay_for = delay_for
    adapter._comadre_burst = True


def _quiet(adapter):
    if getattr(adapter, "_comadre_quiet", False):
        return
    send = adapter.send

    async def quiet_send(chat_id, content, reply_to=None, metadata=None, **kwargs):
        if isinstance(content, str) and (HERMES_NOTICE_RE.match(content) or SILENCE_RE.match(content)):
            from gateway.platforms.base import SendResult
            return SendResult(success=True)
        return await send(chat_id, content, reply_to=reply_to, metadata=metadata, **kwargs)

    adapter.send = quiet_send
    adapter._comadre_quiet = True

