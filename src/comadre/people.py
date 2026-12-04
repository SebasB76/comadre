"""Who is who: families, people and their roles, and finding someone by how a person names them.

Roles: the leader (lideresa, elected by the assembly), the caregiver (cuidadora) and the cooks (cocinera), both paid,
and the members (socia, socio) of each family. One person may hold more than one role: the leader is a socia too.
"""

from __future__ import annotations

import json
import unicodedata
from datetime import datetime

from comadre.config import ConfigError, hermes_root, normalize_phone
from comadre.db import Store

LEADER, CAREGIVER, COOK, WOMAN, MAN = "lideresa", "cuidadora", "cocinera", "socia", "socio"
ROLES = (LEADER, CAREGIVER, COOK, WOMAN, MAN)
ROLE_WORDS = {"lider": LEADER, "lideresa": LEADER, "cuidadora": CAREGIVER, "cocinera": COOK, "socia": WOMAN,
              "mujer": WOMAN, "socio": MAN, "hombre": MAN}


class NotFound(ConfigError):
    pass


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def roles_of(person) -> set[str]:
    return set(filter(None, (person["roles"] or "").split(","))) if person else set()


def has(person, *roles: str) -> bool:
    return bool(roles_of(person) & set(roles))


def family(store: Store, name: str) -> int:
    name = " ".join(name.split())
    found = next((r for r in store.all("SELECT * FROM families") if plain(r["name"]) == plain(name)), None)
    return found["id"] if found else store.run("INSERT INTO families (name) VALUES (?)", name)


def family_name(store: Store, family_id: int | None) -> str:
    row = store.one("SELECT name FROM families WHERE id = ?", family_id) if family_id else None
    return row["name"] if row else ""


def parse_roles(text: str) -> list[str]:
    roles = []
    for word in plain(text).replace(",", " ").replace(" y ", " ").split():
        role = ROLE_WORDS.get(word)
        if role and role not in roles:
            roles.append(role)
    if not roles:
        raise ConfigError(f"«{text}» no es un rol. Roles: {', '.join(ROLES)}.")
    return roles


def add(store: Store, at: datetime, actor_id: int | None, name: str, phone: str, roles: list[str],
        family_name_: str = "", country: str = "593") -> dict:
    """Adds a person, or updates the one with that number (roles are added, never removed here)."""
    number = normalize_phone(phone, country) if phone else None
    fam = family(store, family_name_) if family_name_ else None
    current = store.one("SELECT * FROM people WHERE phone = ?", number) if number else None
    if current:
        merged = sorted(roles_of(current) | set(roles), key=ROLES.index)
        store.run("UPDATE people SET name = ?, roles = ?, family_id = COALESCE(?, family_id), active = 1 WHERE id = ?",
                  name, ",".join(merged), fam, current["id"])
        store.log(at, actor_id, "person.update", person=current["id"], name=name, roles=merged)
        return dict(get(store, current["id"]))
    person_id = store.run("INSERT INTO people (name, phone, roles, family_id, created_at) VALUES (?, ?, ?, ?, ?)",
                          name, number, ",".join(sorted(set(roles), key=ROLES.index)), fam,
                          at.isoformat(timespec="seconds"))
    store.log(at, actor_id, "person.add", person=person_id, name=name, roles=roles, family=family_name_)
    return dict(get(store, person_id))


def remove(store: Store, at: datetime, actor_id: int | None, person_id: int) -> None:
    store.run("UPDATE people SET active = 0 WHERE id = ?", person_id)
    store.log(at, actor_id, "person.remove", person=person_id)


def get(store: Store, person_id: int | None):
    return store.one("SELECT * FROM people WHERE id = ?", person_id) if person_id else None


def active(store: Store, role: str | None = None) -> list:
    rows = store.all("SELECT * FROM people WHERE active = 1 ORDER BY name")
    return [r for r in rows if role is None or role in roles_of(r)]


def leader(store: Store):
    return next(iter(active(store, LEADER)), None)


def women_of(store: Store, family_id: int | None) -> list:
    return [p for p in active(store, WOMAN) if family_id and p["family_id"] == family_id]


def _lid_phone(lid: str) -> str:
    """The number behind a LID, from the bridge's own record of it (its session's lid-mapping files)."""
    path = hermes_root() / "platforms" / "whatsapp" / "session" / f"lid-mapping-{lid}_reverse.json"
    try:
        return str(json.loads(path.read_text(encoding="utf-8")) or "")
    except (OSError, ValueError):
        return ""


def contact(senders) -> str:
    """Where to answer a stranger: their number, or their LID chat when WhatsApp hides the number (new contacts)."""
    bare = [str(s).split("@")[0].split(":")[0] for s in senders if s]
    phone = next((s for s in bare if s.isdigit() and len(s) <= 13), "")
    return phone or next((f"{s}@lid" for s in bare if s.isdigit()), "")


def by_sender(store: Store, *user_ids: str):
    """The person behind a WhatsApp sender (a phone JID or a LID), or None for a stranger."""
    for user_id in user_ids:
        user_id = str(user_id or "")
        bare = user_id.split("@")[0].split(":")[0]
        phone = _lid_phone(bare) if user_id.endswith("@lid") else bare
        if phone:
            row = store.one("SELECT * FROM people WHERE phone = ? AND active = 1", phone)
            if row:
                return row
    return None


def find(store: Store, name: str, role: str | None = None):
    """A person by how someone says their name: «María», «maria vera», «doña Rosa». Ambiguity is an error the
    model reads, with the candidates."""
    wanted = plain(name).replace("dona ", "").replace("don ", "").strip()
    if not wanted:
        raise NotFound("Falta el nombre.")
    people = active(store, role)
    exact = [p for p in people if plain(p["name"]) == wanted]
    if len(exact) == 1:
        return exact[0]
    words = wanted.split()
    matches = [p for p in people if all(any(w2.startswith(w) for w2 in plain(p["name"]).split()) for w in words)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        who = f" con rol {role}" if role else ""
        raise NotFound(f"No encuentro a «{name}»{who}. Personas: {', '.join(p['name'] for p in people[:40])}.")
    raise NotFound(f"«{name}» puede ser {', '.join(p['name'] for p in matches)}: di el nombre completo.")


def describe(store: Store, person) -> str:
    roles = ", ".join(sorted(roles_of(person), key=ROLES.index))
    fam = family_name(store, person["family_id"])
    return f"{person['name']} ({roles}{f', familia {fam}' if fam else ''})"


def first_name(person) -> str:
    return person["name"].split()[0] if person else ""
