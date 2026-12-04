# Comadre

Comadre is a WhatsApp assistant for the leader of a rural cacao community. It supports a two-stage pilot, *Fogón Común y Cosecha a su Nombre*:

1. **Fogón Común.** A shared kitchen feeds 25 families, and a daycare runs next to it.
2. **Cosecha a su Nombre.** The harvest is sold in each woman's name.

Comadre keeps the records, follows up on them and notifies the community. The leader stays in charge. People use it with poll buttons and voice notes, so nobody has to type.

- **Fogón:** a fair rotation of the men's shifts (firewood, water, pots). Each man gets a reminder the evening before. If a shift is still unconfirmed in the morning, Comadre asks the other men to cover it. The cook marks who actually showed up.
- **Lunches, contributions and gas:** a headcount poll each morning, a record of each family's contributions, and a warning before the gas runs out.
- **Daycare:** the caregiver ticks children in and out. The mother is told each time. A pickup by someone who isn't on the child's list alerts the mother and the leader.
- **Harvest:** each delivery is recorded in the woman's name and she gets a receipt. When a man sells, each woman confirms the money reached her. Commissions are released only after every woman confirms, and a sale below the floor price alerts the leader.
- **Assembly:** on Friday the leader reviews the weekly summary. On Saturday it goes to the community group, as text and as a voice note. Agreements are followed up with whoever is responsible.
- **Pilot metrics:** the hours each woman got back, measured from the lunches and the daycare hours, next to the "24-hour clock" survey taken before and after.

Comadre runs on [Hermes Agent](https://github.com/NousResearch/hermes-agent) with Hermes's WhatsApp bridge, in a single Docker container. See `AGENTS.md` for how it is built and `docs/guia/` for how to use and deploy it.

```bash
uv sync
uv run comadre demo        # a made-up community of 25 families
uv run comadre simular     # live through its last 6 days
uv run comadre resumen     # the week's summary
```
