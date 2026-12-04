"""Pages opened from a link in a WhatsApp message, for what is easier to see or fill on a screen than in a poll.

Each link is personal and never expires: /v/<token>/<view>, where the token is the person's id signed with WEB_KEY
(HMAC). A tampered or unknown token is a 404, like the panel. The assembly page also opens with the community's
token, which names nobody.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

from comadre import people
from comadre.config import load_secrets

COMMUNITY = "community"
SLUGS = {"harvest": "cosecha", "clock": "reloj", "panel": "panel", "daycare": "guarderia", "weigh": "pesar",
         "assembly": "asamblea", "finds": "novedades"}
VIEWS = {slug: view for view, slug in SLUGS.items()}


def key() -> str:
    secrets = load_secrets()
    return secrets.get("WEB_KEY") or os.environ.get("WEB_KEY") or secrets.get("PANEL_KEY", "")


def base_url() -> str:
    return (os.environ.get("COMADRE_PANEL_URL") or load_secrets().get("PANEL_URL", "")).rstrip("/")


def _sign(subject: str, secret: str) -> str:
    digest = hmac.new(secret.encode(), f"comadre-web:{subject}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:22]


def token(person_id: int | str) -> str:
    return f"{person_id}.{_sign(str(person_id), key())}"


def resolve(store, given: str):
    """The active person a token belongs to, COMMUNITY for the community's token, or None."""
    secret = key()
    subject, _, signature = given.partition(".")
    if not (secret and subject and signature):
        return None
    if not hmac.compare_digest(signature, _sign(COMMUNITY if subject == "c" else subject, secret)):
        return None
    if subject == "c":
        return COMMUNITY
    person = people.get(store, int(subject)) if subject.isdigit() else None
    return person if person and person["active"] else None


def allowed(who, view: str) -> bool:
    if who == COMMUNITY:
        return view in ("assembly", "finds")
    if who is None:
        return False
    if view == "harvest":
        return people.has(who, people.WOMAN)
    if view == "panel":
        return people.has(who, people.LEADER)
    if view == "daycare":
        return people.has(who, people.CAREGIVER, people.LEADER)
    if view == "weigh":
        return people.has(who, people.MAN, people.LEADER)
    return view in ("clock", "assembly", "finds")


def link(app, person, view: str) -> str | None:
    """The person's link to `view` (harvest, clock, panel, daycare, weigh, assembly); None without PANEL_URL or a
    key, or when the view is not for them. `person` None is the community (the assembly page)."""
    base = base_url()
    if not base or not key() or view not in SLUGS:
        return None
    if person is None:
        return f"{base}/v/c.{_sign(COMMUNITY, key())}/{SLUGS[view]}" if allowed(COMMUNITY, view) else None
    if not allowed(person, view):
        return None
    return f"{base}/v/{token(person['id'])}/{SLUGS[view]}"
