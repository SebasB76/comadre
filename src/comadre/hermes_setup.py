"""`comadre hermes`: sets up Hermes Agent's default profile as Comadre. Idempotent; runs on every container boot.

One WhatsApp number, one profile: Hermes' bridge belongs to the default profile, so Comadre lives there, with no
profile routing. A volume that held Vinci keeps its profiles parked aside (deploy/boot.sh), and the routes it left
in config.yaml are removed here.

- config.yaml: the model, Comadre's MCP tools (`comadre mcp`) and nothing that touches files, a shell or the web;
  Spanish voice notes in and out; the plugin `comadre` (hermes/plugins/comadre) sorts every WhatsApp message first.
- .env: WhatsApp as a bot that hears any number and every group message (the plugin drops strangers and other groups).
- SOUL.md and the `comadre` skill (hermes/SOUL.md, hermes/SKILL.md), pinned in every chat.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import socket
import sys
from pathlib import Path

import yaml

from comadre import menu
from comadre.config import (REPO_ROOT, config_path, data_dir, hermes_root, load_config, load_secrets,
                            normalize_phone, secrets_path, update_secrets)

MARKER = "Generado por `comadre hermes`: se sobrescribe en cada arranque"
TEMPLATES = REPO_ROOT / "hermes"
PLUGIN = "comadre"
TOOLSETS = ["mcp-comadre", "memory", "clarify", "skills", "tts"]
BLOCKED = ["terminal", "file", "code_execution", "browser", "computer_use", "delegation", "cronjob", "kanban", "vision",
           "video", "image_gen", "video_gen", "todo", "connections", "homeassistant", "spotify", "x_search", "a2a",
           "web", "search", "session_search"]
MODEL_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "ZAI_API_KEY",
              "KIMI_API_KEY", "DASHSCOPE_API_KEY", "GROQ_API_KEY")
VOICE = {"tts": {"provider": "edge", "edge": {"voice": "es-EC-AndreaNeural"}}}
MENTIONS = [r"(?i)(?<![\w@])@?comadre\w*\b", r"^\[(?:ptt|audio) received\]$"]


def _merge(base: dict, extra: dict) -> dict:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _write(path: Path, text: str, mode: int | None = None) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    return True


def _render(template: Path, values: dict[str, str]) -> str:
    text = template.read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def _bot_bin() -> Path:
    found = Path(sys.prefix) / "bin" / "comadre"
    return found if found.exists() else Path(shutil.which("comadre") or found)


def setup() -> list[str]:
    cfg = load_config()
    root = hermes_root()
    secrets = load_secrets()
    test = cfg.raw.get("test") or {}
    done: list[str] = []
    bot = str(_bot_bin())
    env = {"COMADRE_DATA": str(data_dir()), "COMADRE_CONFIG": str(config_path()),
           "COMADRE_SECRETS": str(secrets_path()), "COMADRE_HERMES_ROOT": str(root)}
    for key in ("COMADRE_NOW", "COMADRE_TTS", "COMADRE_PANEL_URL"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    if test.get("whatsapp_puente"):
        env["COMADRE_BRIDGE"] = str(test["whatsapp_puente"])
    # Vinci's Coolify variables work as they are: the same app, the same key.
    provider = (os.environ.get("COMADRE_PROVIDER") or os.environ.get("VINCI_PROVIDER")
                or cfg.raw.get("model", {}).get("provider", "deepseek"))
    model = (os.environ.get("COMADRE_MODEL") or os.environ.get("VINCI_MODEL")
             or cfg.raw.get("model", {}).get("name", "deepseek-flash"))

    managed = {
        "model": {"provider": provider, "default": model},
        "timezone": str(cfg.tz),
        "platform_toolsets": {"whatsapp": TOOLSETS, "cli": TOOLSETS,
                              "cron": [t for t in TOOLSETS if t not in ("clarify", "tts")]},
        "agent": {"disabled_toolsets": BLOCKED},
        "tools": {"tool_search": {"enabled": "off"}},
        "skills": {"auto_load": ["comadre"], "project_discovery": False},
        "compression": {"threshold_tokens": 120_000},
        "mcp_servers": {"comadre": {"command": bot, "args": ["mcp"], "env": env, "timeout": 120,
                                    "tools": {"resources": False, "prompts": False}}},
        "approvals": {"deny": ["*secrets.env*", "*comadre.db*"]},
        "unauthorized_dm_behavior": "ignore",
        "display": {"suppress_warning_notifications": True, "busy_ack_enabled": False,
                    "platforms": {"whatsapp": {"tool_progress": "off", "busy_ack_detail": False}}},
        "stt": {"language": "es"},
        **copy.deepcopy(VOICE),
        "onboarding": {"profile_build": "off"},
        "gateway": {"message_timestamps": {"enabled": True}, "multiplex_profiles": False},
        "whatsapp": {"reply_prefix": "", "unauthorized_dm_behavior": "ignore", "mention_patterns": MENTIONS},
        "plugins": {"entries": {PLUGIN: {"allow_gateway_injection": True}}},
    }
    if test.get("whatsapp_puente"):  # E2E: the stand-in bridge already running on its own port
        managed["whatsapp"]["bridge_port"] = int(str(test["whatsapp_puente"]).rsplit(":", 1)[1])
        managed["whatsapp"]["bridge_script"] = str(test["whatsapp_script"])
    else:
        launcher = _bridge_launcher(root)
        if launcher:
            managed["whatsapp"]["bridge_script"] = str(launcher)
    config_file = root / "config.yaml"
    current = yaml.safe_load(config_file.read_text(encoding="utf-8")) if config_file.exists() else {}
    current = current if isinstance(current, dict) else {}
    merged = _merge(copy.deepcopy(current), managed)
    merged["model"].pop("base_url", None)  # a seeded OpenRouter base_url would send another provider's calls there
    merged.get("gateway", {}).pop("profile_routes", None)  # Vinci's, if this volume held it
    merged.get("whatsapp", {}).pop("group_allowed_chats", None)
    if not test.get("whatsapp_puente"):
        merged.get("whatsapp", {}).pop("bridge_port", None)
        if "bridge_script" not in managed["whatsapp"]:
            merged.get("whatsapp", {}).pop("bridge_script", None)
    plugins = merged.setdefault("plugins", {})
    enabled = [p for p in (plugins.get("enabled") or []) if p in (PLUGIN,)]
    plugins["enabled"] = enabled + ([PLUGIN] if PLUGIN not in enabled else [])
    if merged != current or not config_file.exists():
        _write(config_file, yaml.safe_dump(merged, allow_unicode=True, sort_keys=False))
        done.append("config.yaml")

    paired = (root / "platforms" / "whatsapp" / "session" / "creds.json").exists()
    dotenv = {"WHATSAPP_MODE": "bot", "WHATSAPP_ALLOW_ALL_USERS": "true", "WHATSAPP_GROUP_POLICY": "open",
              "WHATSAPP_REQUIRE_MENTION": "false", **{k: os.environ[k] for k in MODEL_KEYS if os.environ.get(k)}}
    if paired:
        dotenv["WHATSAPP_ENABLED"] = "true"
    leader = secrets.get("COMADRE_LIDERESA") or os.environ.get("COMADRE_LIDERESA", "")
    if leader:  # without a home channel Hermes tells the chat, in English, to set one
        dotenv["WHATSAPP_HOME_CHANNEL"] = normalize_phone(leader, cfg.country)
    if update_secrets(dotenv, remove=("WHATSAPP_ALLOWED_USERS", "WHATSAPP_GROUP_ALLOWED_USERS"), path=root / ".env"):
        done.append(".env")

    values = {"MARKER": MARKER, "BOT": bot, "ENV": json.dumps(env), "COMMUNITY": cfg.name,
              "LEADER": secrets.get("COMADRE_LIDERESA_NOMBRE", "la lideresa"),
              "GREETINGS": json.dumps(sorted(menu.GREETINGS), ensure_ascii=False).replace("'", "\\'")}
    if _write(root / "SOUL.md", _render(TEMPLATES / "SOUL.md", values)):
        done.append("SOUL.md")
    if _write(root / "skills" / "comadre" / "comadre" / "SKILL.md", _render(TEMPLATES / "SKILL.md", values)):
        done.append("skill")
    plugin_changed = False
    for source in sorted((TEMPLATES / "plugins" / PLUGIN).glob("*.*")):
        plugin_changed |= _write(root / "plugins" / PLUGIN / source.name, _render(source, values))
    if plugin_changed:
        done.append("plugin")
        _reload_plugins(root)
    if not paired:
        done.append("⚠ WhatsApp sin vincular")
    return done


def _bridge_launcher(root: Path) -> Path | None:
    """Comadre's launcher next to Hermes' bridge.js (bridge.js plus POST /comadre-profile); None before the bridge
    is installed."""
    for bridge in (root / "scripts" / "whatsapp-bridge", root / "hermes-agent" / "scripts" / "whatsapp-bridge"):
        if (bridge / "bridge.js").exists():
            for name in ("comadre-bridge.js", "profile.js", "url_button.js"):
                _write(bridge / name, (TEMPLATES / "whatsapp" / name).read_text(encoding="utf-8"))
            return bridge / "comadre-bridge.js"
    return None


def _reload_plugins(root: Path) -> None:
    """A running gateway loads the plugin now (its control socket's reload-plugins verb)."""
    sock = root / "gateway.sock"
    pointer = root / "gateway.sock.path"
    if not sock.exists() and pointer.is_file():
        sock = Path(pointer.read_text(encoding="utf-8-sig").strip())
    if not sock.exists():
        return
    request = {"verb": "reload-plugins", "id": 1, "protocol": 1, "params": {"home": str(root)}}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(30)
            conn.connect(str(sock))
            conn.sendall(json.dumps(request).encode() + b"\n")
            conn.makefile("rb").readline()
    except OSError:
        pass
