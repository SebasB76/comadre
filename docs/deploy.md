# Deploying Comadre (Coolify)

Comadre runs in the same Coolify app that ran Vinci, with the same volume, number and model key.

## Switching the app from Vinci to Comadre

1. In Vinci's app in Coolify, open **General → Source** and change the repository to `SebasB76/comadre`, branch `main`.
   Leave **Build Pack** on Dockerfile, the port on 8787, and the volume on `/opt/data`.
2. Environment variables can stay as they are. `VINCI_PROVIDER`, `VINCI_MODEL` and `DEEPSEEK_API_KEY` work unchanged.
   Optionally add `COMADRE_LIDERESA_NOMBRE` with the leader's name.
3. Press **Redeploy** and wait for **Healthy**.

On its first boot, `deploy/boot.sh`:

- Moves every piece of Vinci's data (profiles, the students' folders, Hermes' sessions and state, skills, plugins and
  cron) into `/opt/data/vinci-archivo/`. Nothing is deleted.
- Keeps `platforms/whatsapp/session`, so the number stays linked without scanning a QR code.
- Carries over from Vinci's `secrets.env`: the captain's number as `COMADRE_LIDERESA`, plus `PANEL_KEY` and
  `AGENT_KEY`. `comadre remoto` therefore works with the key Vinci's remote access used.

## Back to Vinci

1. With Comadre still running, put Vinci's data back from the PC (or from Coolify's Terminal):
   `comadre remoto run 'cd /opt/data && mkdir -p comadre-archivo && mv comadre comadre-archivo/ && for i in vinci-archivo/*; do mv "$i" .; done && rmdir vinci-archivo'`
2. Point the source back to `SebasB76/vinci` and press **Redeploy**. Vinci's boot rewrites Hermes' config.yaml and .env.

## The leader's panel

The panel is served at `https://<app domain>/p/<PANEL_KEY>`. Comadre sends the leader this link when she writes
`/panel`. It needs the app's domain as the Coolify variable `PANEL_URL` (for example `https://vinci.example.com`).
The next boot copies it into `secrets.env`.

## Day to day

- `comadre remoto run comadre doctor`: leader, people, group, WhatsApp bridge, last scheduled job.
- `comadre remoto logs` and `comadre remoto logs gateway -n 200`.
- `comadre remoto run comadre resumen`: the week's summary as it would go out.
- The demo community: `comadre remoto run comadre demo` and `comadre remoto run comadre simular`. Only on an empty
  community: the demo never touches a registered one. While it exists, its people answer their polls live (the clock
  does it), so the leader sees a working week. `comadre remoto run comadre demo --borrar` removes it before the real
  community starts.
- `comadre remoto run comadre lideresa <phone> "<name>"`: another person takes the leader role.
- `comadre remoto run comadre perfil`: sets the number's WhatsApp photo (`hermes/whatsapp/comadre.png`) and name
  («Comadre»), through the bridge's `/comadre-profile` route that `comadre hermes` adds.
