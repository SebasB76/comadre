#!/bin/bash
# Prepares Comadre on every container start, as the hermes user (deploy/cont-init.sh).
set -uo pipefail
export HOME=/opt/data
APP=/opt/comadre
BOT="$APP/.venv/bin/comadre"
say() { echo "[comadre] $*"; }

BOOT_LOG=/opt/data/logs/boot.log
mkdir -p "$(dirname "$BOOT_LOG")" /opt/data/comadre
[ -f "$BOOT_LOG" ] && tail -n 2000 "$BOOT_LOG" > "$BOOT_LOG.tmp" && mv "$BOOT_LOG.tmp" "$BOOT_LOG"
exec > >(tee -a "$BOOT_LOG") 2>&1
say "boot $(date '+%Y-%m-%d %H:%M:%S')"

# A volume that held Vinci: its students' data goes aside, untouched, so Vinci can come back from it
# (docs/guia/servidor.md, «Volver a Vinci»). The WhatsApp session stays: Comadre keeps the number.
if [ -d /opt/data/vinci ] && [ ! -d /opt/data/vinci-archivo ]; then
  ARCHIVE=/opt/data/vinci-archivo
  mkdir -p "$ARCHIVE"
  "$APP/.venv/bin/python" - <<'EOF'
from pathlib import Path
from comadre.config import parse_env_file, update_secrets
old = Path("/opt/data/vinci/secrets.env")
values = parse_env_file(old) if old.exists() else {}
carry = {"COMADRE_LIDERESA": values.get("WHATSAPP_CAPTAIN", ""), "PANEL_KEY": values.get("PANEL_KEY", ""),
         "AGENT_KEY": values.get("AGENT_KEY", "")}
update_secrets({k: v for k, v in carry.items() if v})
print(f"[comadre] de Vinci: {', '.join(k for k, v in carry.items() if v) or 'nada'}")
EOF
  for item in vinci profiles sessions skills cron memories SOUL.md state.db state.db-wal state.db-shm kanban.db \
              shared-state.db plugins pending_messages; do
    [ -e "/opt/data/$item" ] && mv "/opt/data/$item" "$ARCHIVE/$item"
  done
  cp /opt/data/config.yaml "$ARCHIVE/config.yaml" 2>/dev/null
  cp /opt/data/.env "$ARCHIVE/.env" 2>/dev/null
  say "Vinci archivado en $ARCHIVE"
fi

# The repo's config.toml on every start: a change ships with a deploy.
cp "$APP/config.toml" "$COMADRE_CONFIG"

# Coolify's variables only fill keys secrets.env lacks.
"$APP/.venv/bin/python" - <<'EOF'
import os
from comadre.config import load_secrets, update_secrets
current = load_secrets()
wanted = {k: os.environ[k] for k in ("COMADRE_LIDERESA", "COMADRE_LIDERESA_NOMBRE", "PANEL_KEY", "AGENT_KEY",
                                     "PANEL_URL") if os.environ.get(k) and not current.get(k)}
if wanted:
    update_secrets(wanted)
print(f"[comadre] secrets.env: {', '.join(sorted(wanted)) or 'sin cambios'}")
EOF
grep -q '^PANEL_KEY=.' "$COMADRE_SECRETS" 2>/dev/null || "$BOT" panel --nueva-clave >/dev/null

# Hermes mirrors its read-only bridge to the volume once and then keeps that copy: refresh it from the image.
rm -rf /opt/data/scripts/whatsapp-bridge
mkdir -p /opt/data/scripts && cp -a /opt/hermes/scripts/whatsapp-bridge /opt/data/scripts/

if "$BOT" hermes; then
  rm -f /opt/data/comadre/boot-failed
  say "listo"
else
  touch /opt/data/comadre/boot-failed
  say "comadre hermes falló: Comadre arranca sin su perfil hasta que se arregle la causa y se reinicie"
fi
