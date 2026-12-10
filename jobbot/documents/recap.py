"""Page récap du jour : outputs/AAAA-MM-JJ/recap.html.

Une carte par offre : lien pour postuler, entreprise, poste, piste, points à vérifier,
lettre (PDF + texte avec bouton « Copier »). Page autonome, sans dépendance externe.
"""

from __future__ import annotations

import html
from datetime import date
from pathlib import Path

from ..settings import Settings
from ..storage import OfferStore
from ..textutils import french_date
from .bundle import Bundle, day_dir, load_bundle

_CSS = """
:root { color-scheme: light dark; --bg:#f6f7f9; --card:#fff; --text:#1d2330; --muted:#5d6676; --line:#e2e5ea;
        --accent:#2456d6; --ok:#1f8a4c; --warn:#a15c00; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#14171c; --card:#1d2129; --text:#e6e8ec; --muted:#9aa3b2; --line:#2c323d; --accent:#7ea2ff;
          --ok:#5cc98a; --warn:#f0b35a; } }
* { box-sizing: border-box; }
body { margin:0; font: 15px/1.5 "Segoe UI", system-ui, sans-serif; background:var(--bg); color:var(--text); }
main { max-width: 920px; margin: 0 auto; padding: 32px 20px 64px; }
h1 { font-size: 24px; margin: 0 0 4px; }
.sub { color: var(--muted); margin: 0 0 28px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:20px 22px; margin-bottom:18px; }
.card.sent { opacity: .6; }
.head { display:flex; justify-content:space-between; gap:12px; align-items:baseline; flex-wrap:wrap; }
.head h2 { font-size:18px; margin:0; }
.num { color: var(--muted); font-weight: 400; }
.tag { font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); }
.tag.sent { color: var(--ok); }
.meta { color: var(--muted); margin: 4px 0 12px; }
.flags { margin: 0 0 12px; padding-left: 20px; color: var(--warn); }
.actions { display:flex; gap:10px; flex-wrap:wrap; margin-bottom: 12px; }
.actions a, .actions button { font: inherit; font-size:14px; padding:7px 14px; border-radius:7px; cursor:pointer;
  border:1px solid var(--line); background:transparent; color:var(--text); text-decoration:none; }
.actions a.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
details summary { cursor: pointer; color: var(--muted); }
pre { white-space: pre-wrap; font: inherit; margin: 10px 0 0; padding: 14px; border-radius: 8px;
      background: var(--bg); border: 1px solid var(--line); }
.done { color: var(--muted); font-size: 13px; margin-top: 8px; }
"""

_JS = """
document.querySelectorAll('button[data-copy]').forEach(btn => btn.addEventListener('click', async () => {
  const text = document.getElementById(btn.dataset.copy).textContent;
  try { await navigator.clipboard.writeText(text); btn.textContent = 'Copiée ✓'; }
  catch (e) { btn.textContent = 'Copie impossible : sélectionne le texte'; }
  setTimeout(() => { btn.textContent = 'Copier la lettre'; }, 2000);
}));
"""


def _card(index: int, bundle: Bundle, status: str, day: Path) -> str:
    e = html.escape
    offer = bundle.offer
    sent = status == "sent"
    apply_url = offer.apply_url or offer.url
    pdf_rel = bundle.letter_pdf.relative_to(day).as_posix() if bundle.letter_pdf.is_relative_to(day) \
        else bundle.letter_pdf.as_uri()
    number = bundle.folder.name.split("_", 1)[0]
    meta = " · ".join(x for x in (offer.location, offer.source, f"début : {offer.start_date}" if offer.start_date else "") if x)
    flags = "".join(f"<li>{e(f)}</li>" for f in offer.flags)
    letter_id = f"lettre-{index}"
    return f"""
<article class="card{' sent' if sent else ''}">
  <div class="head">
    <h2><span class="num">{e(number)} ·</span> {e(offer.company or 'Entreprise inconnue')}</h2>
    <span class="tag{' sent' if sent else ''}">{'Envoyée' if sent else e(offer.kind)}</span>
  </div>
  <div class="meta">{e(offer.title)}{(' — ' + e(meta)) if meta else ''}</div>
  {f'<ul class="flags">{flags}</ul>' if flags else ''}
  <div class="actions">
    <a class="primary" href="{e(apply_url)}" target="_blank" rel="noopener">Postuler</a>
    <a href="{e(pdf_rel)}" target="_blank">Lettre PDF</a>
    <button type="button" data-copy="{letter_id}">Copier la lettre</button>
  </div>
  <details><summary>Voir la lettre</summary><pre id="{letter_id}">{e(bundle.letter_text)}</pre></details>
  {'' if sent else f'<div class="done">Une fois envoyée : <code>python -m jobbot envoyee {e(number)}</code></div>'}
</article>"""


def write_recap(day: Path, items: list[tuple[Bundle, str]]) -> Path:
    """Écrit `day/recap.html` à partir des dossiers du jour et de leur statut (ready / sent)."""
    day.mkdir(parents=True, exist_ok=True)
    try:
        label = french_date(date.fromisoformat(day.name))
    except ValueError:
        label = day.name
    todo = sum(1 for _, status in items if status != "sent")
    count = f"{len(items)} offre{'s' if len(items) > 1 else ''}"
    cards = "".join(_card(i, b, status, day) for i, (b, status) in enumerate(items, start=1))
    page = (
        f'<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Offres du {html.escape(label)}</title><style>{_CSS}</style></head><body><main>"
        f"<h1>Offres du {html.escape(label)}</h1>"
        f'<p class="sub">{count} · {todo} à envoyer</p>{cards}'
        f"</main><script>{_JS}</script></body></html>"
    )
    path = day / "recap.html"
    path.write_text(page, encoding="utf-8")
    return path


def recap_for_day(settings: Settings, store: OfferStore, today: date) -> Path | None:
    """(Re)génère la page récap du jour à partir de la base. None s'il n'y a aucune offre ce jour-là."""
    day = day_dir(settings.outputs_dir, today)
    items: list[tuple[Bundle, str]] = []
    for stored in store.list("ready", "sent"):
        folder = Path(stored.folder) if stored.folder else None
        if folder is None or folder.parent.resolve() != day.resolve() or not folder.is_dir():
            continue
        items.append((load_bundle(folder), stored.status))
    if not items:
        return None
    items.sort(key=lambda item: item[0].folder.name)
    return write_recap(day, items)
