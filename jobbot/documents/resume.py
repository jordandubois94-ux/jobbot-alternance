"""CV : seule l'ACCROCHE est adaptée à l'offre, tout le reste vient du CV maître tel quel.

Le CV maître est un fichier Markdown (`# Nom`, ligne de titre, ligne de contact,
`## SECTIONS`, `### Postes | dates`, puces `- ...`). On remplace le contenu de la section
« RÉSUMÉ PROFESSIONNEL » (l'accroche) et on garde absolument tout le reste.
"""

from __future__ import annotations

import html
import logging
import re

from ..llm import LLMClient, LLMError
from ..models import JobOffer
from ..textutils import clean_job_title, norm, truncate
from . import guard

log = logging.getLogger("jobbot.resume")

_HEADING = re.compile(r"^##\s+(.+?)\s*$")
_ACCROCHE_KEYS = ("resume", "profil", "accroche", "summary", "objectif", "a propos")


# --------------------------------------------------------------------------
# Lecture / remplacement de l'accroche
# --------------------------------------------------------------------------
def _accroche_bounds(lines: list[str]) -> tuple[int, int] | None:
    """(index de la 1re ligne du corps, index de la section suivante) ou None."""
    start = None
    for i, line in enumerate(lines):
        match = _HEADING.match(line)
        if not match:
            continue
        if start is not None:
            return start, i
        if any(key in norm(match.group(1)) for key in _ACCROCHE_KEYS):
            start = i + 1
    return (start, len(lines)) if start is not None else None


def get_accroche(md: str) -> str:
    lines = md.split("\n")
    bounds = _accroche_bounds(lines)
    if not bounds:
        return ""
    return " ".join(l.strip() for l in lines[bounds[0]:bounds[1]] if l.strip())


def replace_accroche(md: str, new_text: str) -> str:
    lines = md.split("\n")
    bounds = _accroche_bounds(lines)
    if not bounds:
        raise ValueError("Section « RÉSUMÉ PROFESSIONNEL » introuvable dans le CV maître.")
    start, end = bounds
    return "\n".join(lines[:start] + ["", new_text.strip(), ""] + lines[end:])


# --------------------------------------------------------------------------
# Markdown -> HTML (sous-ensemble utilisé par le CV maître)
# --------------------------------------------------------------------------
def _inline(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    # [texte](https://...) -> lien cliquable dans le PDF
    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s\"]+)\)", r'<a href="\2">\1</a>', escaped)


def md_to_html_body(md: str) -> str:
    out: list[str] = []
    bullets: list[str] = []
    header_paragraphs = 0
    seen_h2 = False

    def flush() -> None:
        if bullets:
            out.append("<ul>" + "".join(f"<li>{b}</li>" for b in bullets) + "</ul>")
            bullets.clear()

    for raw in md.split("\n"):
        line = raw.strip()
        if line.startswith("- "):
            bullets.append(_inline(line[2:]))
            continue
        flush()
        if not line:
            continue
        if line.startswith("### "):
            parts = [p.strip() for p in line[4:].split(" | ")]
            meta = " · ".join(parts[1:])
            out.append(
                f'<div class="role"><span class="role-title">{_inline(parts[0])}</span>'
                + (f'<span class="role-meta">{_inline(meta)}</span>' if meta else "") + "</div>"
            )
        elif line.startswith("## "):
            seen_h2 = True
            out.append(f"<h2>{_inline(line[3:])}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{_inline(line[2:])}</h1>")
        elif not seen_h2 and header_paragraphs == 0:
            out.append(f'<p class="tagline">{_inline(line)}</p>')
            header_paragraphs += 1
        elif not seen_h2 and header_paragraphs == 1:
            out.append(f'<p class="contact">{_inline(line)}</p>')
            header_paragraphs += 1
        else:
            out.append(f"<p>{_inline(line)}</p>")
    flush()
    return "".join(out)


CV_CSS = """
@page { size: A4; margin: 0; }
:root { --fs: 9.5pt; --gap: 1; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body { font-family: Calibri, "Segoe UI", "Liberation Sans", Arial, Helvetica, sans-serif;
       font-size: var(--fs); line-height: 1.3; color: #111; }
.page { width: 210mm; padding: 11mm 14mm; }
.page.fixed { height: 296mm; overflow: hidden; }
h1 { font-size: calc(var(--fs) * 2.0); margin: 0 0 calc(2px * var(--gap)); letter-spacing: .3px; }
p { margin: 2px 0; }
.tagline { font-weight: 600; font-size: calc(var(--fs) * 1.1); margin: 0; }
.contact { color: #444; font-size: calc(var(--fs) * .95); margin: 0 0 calc(6px * var(--gap)); }
a { color: inherit; text-decoration: none; }
h2 { font-size: calc(var(--fs) * 1.12); letter-spacing: .6px; border-bottom: 1px solid #888;
     padding-bottom: 1px; margin: calc(9px * var(--gap)) 0 calc(3px * var(--gap)); }
.role { display: flex; justify-content: space-between; gap: 12px; font-weight: 700;
        margin: calc(5px * var(--gap)) 0 1px; }
.role-meta { font-weight: 400; color: #444; white-space: nowrap; }
ul { margin: 1px 0 calc(2px * var(--gap)); padding-left: 15px; }
li { margin: 0 0 calc(1px * var(--gap)); }
"""


def render_cv_html(md: str, title: str) -> str:
    return (
        f'<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
        f"<style>{CV_CSS}</style></head><body><div class=\"page\">{md_to_html_body(md)}</div></body></html>"
    )


# --------------------------------------------------------------------------
# Génération de l'accroche par le LLM (avec garde-fous)
# --------------------------------------------------------------------------
_SYSTEM = """Tu écris l'accroche (résumé professionnel) du CV d'un étudiant en informatique.
Règles absolues :
- Français simple, naturel, direct. 2 ou 3 phrases, entre 40 et 70 mots.
- Tu t'appuies UNIQUEMENT sur les faits du CV maître fourni. Tu n'inventes rien : ni compétence, ni outil, ni expérience, ni chiffre.
- Technologies autorisées (liste complète) : {allowed}. Tu ne cites AUCUNE autre technologie, même si l'offre en parle. Tu ne recopies aucun mot technique ou compliqué de l'offre.
- Tu gardes : étudiant en B2 d'informatique à Efrei Paris, première expérience full-stack en stage.
- Ce que l'étudiant recherche pour CETTE candidature : {goal}. Tu ne mentionnes que cette recherche-là (pas l'autre type de contrat du CV maître).
- Tu peux seulement adapter l'angle au poste visé, en restant sur des faits du CV.
- Pas d'exagération : jamais « je maîtrise », « expert », « solide expérience ». Un cours suivi reste un cours
  (ne le transforme pas en réalisation), et une technologie n'est associée qu'au projet où le CV la cite.
Réponds UNIQUEMENT avec l'accroche : un seul paragraphe, sans titre, sans guillemets, sans liste."""

DEFAULT_GOAL = ("une alternance de développeur web / full-stack à partir de septembre 2027 (09/2027), "
                "en Île-de-France, rythme 2 semaines en entreprise / 1 semaine en cours")

_USER = """CV MAÎTRE (seule source de faits autorisée) :
{master}

ACCROCHE ACTUELLE :
{current}

POSTE VISÉ : {title}
ENTREPRISE : {company}
EXTRAIT DE L'OFFRE (termes techniques masqués) :
{excerpt}
{feedback}"""


def _validate_accroche(text: str, allowed: set[str], reference: str) -> list[str]:
    words = len(text.split())
    problems = guard.check_text(text, allowed, reference)
    if not 25 <= words <= 85:
        problems.append(f"longueur de {words} mots (attendu : 40 à 70)")
    if "efrei" not in norm(text):
        problems.append("Efrei Paris doit apparaître")
    if "2027" not in text:
        problems.append("l'année 2027 (période recherchée) doit apparaître")
    if "\n" in text.strip():
        problems.append("un seul paragraphe attendu")
    return problems


def tailor_accroche(llm: LLMClient | None, offer: JobOffer, master_md: str, profile_text: str,
                    retries: int = 2, goal: str = DEFAULT_GOAL) -> tuple[str, list[str]]:
    """Retourne (accroche, flags). En cas d'échec, l'accroche du CV maître est conservée."""
    current = get_accroche(master_md)
    if llm is None:
        return current, ["accroche du CV maître conservée (IA non utilisée)"]

    allowed = guard.allowed_tech(master_md, profile_text)
    reference = master_md + "\n" + profile_text
    excerpt = guard.redact_unknown_tech(truncate(offer.description, 1200), allowed)
    system = _SYSTEM.format(allowed=", ".join(guard.display_names(allowed)) or "aucune", goal=goal)
    feedback = ""
    for attempt in range(retries + 1):
        prompt = _USER.format(
            master=master_md, current=current, title=clean_job_title(offer.title),
            company=offer.company, excerpt=excerpt, feedback=feedback,
        )
        try:
            text = llm.complete(prompt, system=system, max_tokens=600, temperature=0.3)
        except LLMError as exc:
            log.warning("Accroche : LLM indisponible (%s)", exc)
            return current, ["accroche du CV maître conservée (LLM indisponible)"]
        text = re.sub(r'^["«\s]+|["»\s]+$', "", text.strip())
        problems = _validate_accroche(text, allowed, reference)
        if not problems:
            return text, []
        log.info("Accroche refusée (essai %d) : %s", attempt + 1, "; ".join(problems))
        feedback = "\nTA RÉPONSE PRÉCÉDENTE A ÉTÉ REFUSÉE : " + "; ".join(problems) + ". Corrige ces points."
    return current, ["accroche du CV maître conservée (le texte généré ne respectait pas les règles)"]
