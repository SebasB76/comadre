"""Once a day Comadre looks around the community on her own: trainings, fairs, calls for producers or rural women,
bonuses, weather alerts. A search engine brings candidates, the model keeps only what is real, still ahead or still
open, and close enough to matter; what is new goes to the group with a page that lists it.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import requests

from comadre.app import App, short_date
from comadre.config import load_secrets

log = logging.getLogger(__name__)
MAX_POSTED = 4
KINDS = {"evento": "📣", "capacitacion": "📚", "convocatoria": "📝", "bono": "💵", "alerta": "⚠️", "feria": "🛒"}
DEFAULT = {
    "place": "Baba, Los Ríos",
    "queries": ["Baba Los Ríos", "Los Ríos Ecuador agricultores", "capacitación productores de cacao Ecuador",
                "mujeres rurales Ecuador convocatoria", "Heifer Ecuador", "feria cacao Ecuador",
                "MAG Ecuador agricultores", "Los Ríos lluvias alerta"],
}
PROMPT = """Eres Comadre, la ayudante de la lideresa de una comunidad rural cacaotera en {place}, Ecuador: un fogón
comunitario, una guardería, y mujeres que venden su cacao y su maíz a su nombre. Hoy es {today}.

Te paso resultados de un buscador. Quédate solo con lo que le sirve de verdad a esta comunidad y todavía se puede
aprovechar: eventos, capacitaciones, ferias o convocatorias que aún no pasan (o siguen abiertas), bonos o ayudas a los
que pueden aplicar, y alertas (lluvias, inundaciones) que les toquen. Debe ser en Ecuador y, salvo convocatorias
nacionales, en Los Ríos o cerca. Descarta noticias viejas, de otros países, opinión, publicidad y lo que ya pasó.
Mejor ninguno que uno dudoso. Si varios resultados cuentan lo mismo (el mismo bono, la misma feria), devuelve uno solo,
el más completo. No repitas lo que ya les conté este mes:
{already}

Responde solo JSON: {{"items": [{{"i": <número del resultado>, "titulo": "<máx. 70 caracteres, claro para una
agricultora>", "fecha": "AAAA-MM-DD o vacío si no se sabe", "lugar": "<dónde, o vacío>", "por_que": "<una línea: qué es
y por qué les sirve>", "tipo": "evento|capacitacion|convocatoria|bono|alerta|feria"}}]}}"""


def settings(app: App) -> dict:
    return {**DEFAULT, **(app.cfg.raw.get("scout") or {})}


def search(queries: list[str]) -> list[dict]:
    fixture = os.environ.get("COMADRE_SCOUT_RESULTS")  # E2E: the internet's answer, fixed
    if fixture:
        return json.loads(Path(fixture).read_text(encoding="utf-8"))
    from ddgs import DDGS

    engine, found = DDGS(), {}
    for query in queries:
        for kind in ("news", "text"):
            try:
                rows = getattr(engine, kind)(query, region="xl-es", timelimit="w", max_results=8)
            except Exception as exc:  # no results is an exception too
                log.info("buscador %s «%s»: %s", kind, query, exc)
                continue
            for row in rows:
                url = row.get("url") or row.get("href") or ""
                if url and url not in found:
                    found[url] = {"title": row.get("title", ""), "url": url, "snippet": (row.get("body") or "")[:400],
                                  "date": (row.get("date") or "")[:10], "source": row.get("source", "")}
    return list(found.values())


def _llm(app: App, system: str, content: str) -> str:
    base = os.environ.get("COMADRE_LLM_URL") or "https://api.deepseek.com"
    key = os.environ.get("DEEPSEEK_API_KEY") or load_secrets().get("DEEPSEEK_API_KEY") or "e2e"
    model = os.environ.get("COMADRE_MODEL") or app.cfg.raw.get("model", {}).get("name", "deepseek-flash")
    reply = requests.post(f"{base.rstrip('/')}/chat/completions", timeout=120,
                          headers={"Authorization": f"Bearer {key}"},
                          json={"model": model, "temperature": 0.2, "response_format": {"type": "json_object"},
                                "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": content}]})
    reply.raise_for_status()
    return reply.json()["choices"][0]["message"]["content"] or ""


def pick(app: App, candidates: list[dict]) -> list[dict]:
    listing = "\n".join(f"[{i}] {c['date']} · {c['title']} · {c['source'] or urlparse(c['url']).netloc}\n{c['snippet']}"
                        for i, c in enumerate(candidates))
    told = "\n".join(f"- {f['titulo']}" for f in recent(app)) or "(nada todavía)"
    raw = _llm(app, PROMPT.format(place=settings(app)["place"], today=app.today.isoformat(), already=told), listing)
    try:
        items = json.loads(raw[raw.find("{"):raw.rfind("}") + 1]).get("items") or []
    except ValueError:
        log.warning("el modelo no devolvió JSON: %s", raw[:200])
        return []
    kept, seen = [], [_words(f["titulo"]) for f in recent(app)]
    for item in items:
        i = item.get("i")
        if not isinstance(i, int) or not 0 <= i < len(candidates) or not item.get("titulo"):
            continue
        when = str(item.get("fecha") or "")[:10]
        try:
            if when and date.fromisoformat(when) < app.today:
                continue
        except ValueError:
            when = ""
        words = _words(item["titulo"])
        if any(len(words & other) >= 0.6 * min(len(words), len(other)) for other in seen):
            continue  # the same news from another outlet
        seen.append(words)
        kept.append({**candidates[i], "title": str(item["titulo"])[:90], "when_on": when,
                     "place": str(item.get("lugar") or "")[:60], "why": str(item.get("por_que") or "")[:200],
                     "kind": item.get("tipo") if item.get("tipo") in KINDS else "evento"})
    return kept


def _words(title: str) -> set[str]:
    return {w for w in re.findall(r"\w+", title.lower()) if len(w) > 3}


def line(find) -> str:
    when = f" · {short_date(date.fromisoformat(find['when_on']))}" if find["when_on"] else ""
    place = f" · {find['place']}" if find["place"] else ""
    return f"{KINDS.get(find['kind'], '📣')} *{find['title']}*{when}{place}\n{find['why']}"


def run(app: App) -> bool:
    """Today's look around, for the community's group; True when something new went out."""
    if not app.store.setting("group"):
        return False
    conf = settings(app)
    candidates = [c for c in search(conf["queries"])
                  if not app.store.one("SELECT 1 FROM finds WHERE url = ?", c["url"])]
    if not candidates:
        return False
    try:
        kept = pick(app, candidates[:60])
    except requests.RequestException as exc:
        log.error("el modelo no contestó: %s", exc)
        return False
    chosen = {k["url"] for k in kept[:MAX_POSTED]}
    now = app.now.isoformat(timespec="seconds")
    for c in candidates[:60]:
        k = next((k for k in kept if k["url"] == c["url"]), None)
        app.store.run("INSERT OR IGNORE INTO finds (url, title, when_on, place, why, kind, source, found_at, kept) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", c["url"], (k or c)["title"], (k or {}).get("when_on", ""),
                      (k or {}).get("place", ""), (k or {}).get("why", ""), (k or {}).get("kind", ""),
                      c["source"] or urlparse(c["url"]).netloc, now, int(c["url"] in chosen))
    app.store.log(app.now, None, "scout", looked=len(candidates), kept=len(chosen))
    if not chosen:
        return False
    rows = [app.store.one("SELECT * FROM finds WHERE url = ?", url) for url in chosen]
    rows.sort(key=lambda r: r["when_on"] or "9999")
    intro = ("🔎 Hoy encontré " + ("esto, que le puede servir" if len(rows) == 1 else
                                   f"{len(rows)} cosas que le pueden servir") + " a la comunidad, por si les interesa:")
    from comadre import web
    url = web.link(app, None, "finds")
    text = intro + "\n\n" + "\n\n".join(line(r) for r in rows)
    app.msg.page("grupo", text + "\n\nSi quieren ir a algo, díganme y lo anoto en el calendario.",
                 "Ver lo que encontré", url)
    return True


def recent(app: App, days: int = 30) -> list[dict]:
    since = date.fromordinal(app.today.toordinal() - days).isoformat()
    rows = app.store.all("SELECT * FROM finds WHERE kept = 1 AND found_at >= ? ORDER BY found_at DESC", since)
    return [{"titulo": r["title"], "fecha": r["when_on"], "lugar": r["place"], "por_que": r["why"], "tipo": r["kind"],
             "fuente": r["source"], "url": r["url"], "encontrado": r["found_at"][:10]} for r in rows
            if not r["when_on"] or r["when_on"] >= app.today.isoformat()]
