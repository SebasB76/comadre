"""A vote on one of Comadre's polls, without the model: the plugin hands over the poll id, the chosen options and
who voted; each option's recorded action runs for that person, only if the poll was meant for them.

A poll with several answers (the caregiver's arrivals) sends the whole selection on every change, so each action is
safe to run twice. Unticking does not undo: a mistake is corrected by voice with the leader.
"""

from __future__ import annotations

import json

from comadre import assembly, daycare, harvest, kitchen, menu, metrics, people
from comadre.app import App

HANDLERS = {
    "shift": kitchen.on_vote, "lunch": kitchen.on_lunch, "child": daycare.on_vote, "pick": daycare.on_pick,
    "delivery": harvest.on_delivery, "part": harvest.on_part, "assembly": assembly.on_vote,
    "agreement": assembly.on_agreement, "survey": metrics.on_survey, "photo": daycare.on_photo_consent, "menu": menu.on_vote,
}


def vote(app: App, poll_id: str, selected: list[str], *senders: str) -> list[str]:
    """Runs the votes; returns what to answer the voter (possibly nothing)."""
    poll = app.store.one("SELECT * FROM polls WHERE id = ?", poll_id)
    voter = people.by_sender(app.store, *senders)
    if poll is not None and voter is None and poll["kind"] == "visit" and senders:
        label = next(iter(selected), "")
        action = json.loads(poll["options"]).get(label, "")
        phone = next((s for s in senders if s.isdigit() and len(s) <= 13), senders[0])
        reply = menu.on_visit(app, action.split(":", 1)[-1], phone) if action.startswith("visit:") else None
        return [reply] if reply else []
    if poll is None or voter is None:
        return []
    allowed = json.loads(poll["voters"])
    if allowed and voter["id"] not in allowed:
        return []
    options = json.loads(poll["options"])
    replies = []
    for label in selected:
        action = options.get(label)
        if not action or action == "noop":
            continue
        kind, *rest = action.split(":")
        handler = HANDLERS.get(kind)
        if handler is None:
            continue
        if poll["multi"] and app.store.one("SELECT 1 FROM log WHERE action = 'vote' AND actor_id = ? AND details = ?",
                                           voter["id"], json.dumps({"poll": poll_id, "option": label},
                                                                   ensure_ascii=False)):
            continue  # already ticked: the bridge resends the whole selection on each change
        app.store.log(app.now, voter["id"], "vote", poll=poll_id, option=label)
        reply = handler(app, rest, voter)
        if reply:
            replies.append(reply)
    return replies


def tally(app: App, poll_id: str, votes: list[list]) -> list[str]:
    """A group poll: WhatsApp tells who ticked each option, not who just voted. Each (option, voter) runs once, and
    what Comadre answers each voter goes to them in private: the group already sees the outcome."""
    for label, aliases in votes:
        voter = people.by_sender(app.store, *aliases)
        if voter is None:
            phone = next((a for a in aliases if a.isdigit() and len(a) <= 13), "")
            if phone and not app.store.one("SELECT 1 FROM log WHERE action = 'visit.vote' AND details = ?",
                                           json.dumps({"poll": poll_id, "phone": phone})):
                app.store.log(app.now, None, "visit.vote", poll=poll_id, phone=phone)
                app.msg.text(phone, "Vi tu voto en el grupo, pero todavía no estás registrado y no cuenta. Escríbeme "
                                    "«hola» y toca «Quiero ser parte».")
            continue
        if app.store.one("SELECT 1 FROM log WHERE action = 'vote' AND actor_id = ? AND details = ?", voter["id"],
                         json.dumps({"poll": poll_id, "option": label}, ensure_ascii=False)):
            continue
        for reply in vote(app, poll_id, [label], *aliases):
            app.msg.text(voter, reply)
    return []
