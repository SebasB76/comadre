# AGENTS.md

## Purpose

Comadre is the WhatsApp assistant of the leader (lideresa) of a rural cacao community in Los Ríos, Ecuador. It
supports the pilot *Fogón Común y Cosecha a su Nombre*: a shared kitchen with a daycare next to it, and harvest sold in
each woman's name. It keeps the records, follows them up and tells each person what concerns them. The leader decides.
There is one maintainer, called "the captain" here, as in Vinci.

It reuses Vinci's skeleton (`SebasB76/vinci`): the Hermes Agent image, Hermes' WhatsApp bridge, polls as buttons, the
same Coolify app, the same WhatsApp number and the same model key. None of the ESPOL code is in this repo.

## Status (2026-12-21)

- **Comadre is not deployed.** The Coolify app, volume and WhatsApp number it took from Vinci went to Anton
  (`SebasB76/anton`) on 2026-12-07. Pressing Redeploy there, or changing that app's source, touches Anton.
- `comadre remoto` has no live Comadre to reach. Its data was moved aside in that volume, under
  `/opt/data/legacy-<date>/`, and not deleted.
- Bringing it back is the captain's decision. `docs/deploy.md` describes the switch from Vinci, not from Anton.

## How it works when deployed

- One container on Coolify runs one Hermes gateway, in Hermes' **default profile**: one number, one profile, no
  profile routing. `comadre hermes` (each boot, `deploy/boot.sh`) writes its config.yaml, .env, SOUL.md, the
  `comadre` skill and the plugin.
- `hermes/plugins/comadre/` sorts every WhatsApp message before Hermes does, without the model. It silences unknown
  numbers, runs poll votes (`comadre voto`), answers «hola» with the role's menu of buttons (`menu.py`, through
  `comadre comando`), and turns on the community group. Comadre hears every message in that group and the model
  answers `[silencio]` when it has nothing to add; the plugin never sends that. A voice note gets a voice note back.
  It also sets `_actor` on every tool call from the gateway's session, so tools know who is talking and the model
  cannot fake it.
- What Comadre posts in the group on her own (`community.py`): the day's shifts and events at 6:45, thanks and
  tomorrow at 17:30, a «¿Quién cubre?» poll when a shift is free, event announcements. Never one person's money.
- What Comadre finds on her own (`scout.py`, 12:30, `comadre buscar` by hand): `[scout]` queries go to a search engine
  (ddgs), the model keeps what is real, ahead and near, and what is new goes to the group with the «novedades» page.
- The model's tools are `comadre mcp` (`src/comadre/tools.py`). Each tool checks the caller's roles.
- What happens at a set time runs in the s6 service `comadre-reloj` (`clock.py`), never through the model. Each job
  runs once per slot (the `fired` table).
- The s6 service `comadre-panel` (`panel.py`, port 8787) serves the leader's page at `/p/<PANEL_KEY>` and the
  operator's signed `/agente/` routes.
- All state lives in SQLite at `/opt/data/comadre/comadre.db`. Triggers keep the `log` table append-only, so it is
  the audit trail.
- Demo people have `5930000…` numbers. Their messages go to the `outbox` table, never to WhatsApp.

| Module | What |
|---|---|
| `kitchen.py` | the men's shift rotation, reminder → confirm → cover → the cook verifies; lunches, contributions, gas |
| `daycare.py` | check-in and check-out polls for the caregiver, the mother's notices, pickup list and alerts |
| `harvest.py` | deliveries in her name with a receipt, sales split over the women's stock, each woman confirms, commission per confirmed part |
| `assembly.py` | the weekly summary (Friday to the leader, Saturday to the group, with audio), agreements and their reminders |
| `metrics.py` | hours recovered (lunches + daycare hours) and the «24-hour clock» survey |
| `demo.py` | the made-up community and `comadre simular` |

## Done means

While Comadre is not deployed (see Status), stop after step 3 and say that the change was not run live.

1. Branch, then a PR against `main` with a conventional commit title.
2. If behavior changed, extend `tests/e2e/test_e2e.py` and run `uv run pytest` once at the end. It uses the real
   Hermes gateway, a fake bridge and a scripted model, and takes about a minute.
3. Merge with `gh pr merge <n> --merge --delete-branch --admin` once the checks pass.
4. Ask the captain to press **Redeploy** in Coolify and wait for **Healthy**.
5. From the PC: `comadre remoto run comadre doctor`, then make the change happen for real. The captain's number is
   the leader in the demo.

## Ways to hurt yourself

1. **Real data in the repo.** No real names, numbers or amounts in fixtures, screenshots or issues. The demo is made up.
2. **Two copies on one number.** Vinci and Comadre share the WhatsApp session. Never run both, and never start a
   gateway on the PC with that session.
3. **Leaking a secret.** Never print `secrets.env`. `PANEL_KEY` and `AGENT_KEY` open the community's data.
4. **Touching `vinci-archivo/`.** The first boot moved Vinci's data there, so Vinci can come back from it
   (`docs/deploy.md`). Never delete it.

## Working rules

- Code, comments and docs are English. Spanish only in what a person reads on WhatsApp or in the panel, and in
  `hermes/SOUL.md` and `hermes/SKILL.md`, which shape what the bot says.
- A vote, a menu tap and anything scheduled never call the model. Nobody types commands: no «/…» in what
  people read.
- Each tool checks roles. Never let the model choose who is acting.
- No unit tests: the E2E is the test.
