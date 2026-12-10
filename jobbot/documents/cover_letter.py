"""Lettre de motivation : 3 paragraphes courts, français simple, 1 page A4.

Le LLM n'écrit QUE les 3 paragraphes. L'en-tête, l'objet, la date et la formule de fin sont
assemblés par le code (pas de risque d'erreur de mise en page ni d'invention).
Si le LLM échoue ou ne respecte pas les règles, on utilise `config/lettre_modele.txt`
(modifiable : c'est TON texte de secours, avec {company} et {title}).
"""

from __future__ import annotations

import html
import logging
import re
from datetime import date
from pathlib import Path

from ..llm import LLMClient, LLMError
from ..models import JobOffer
from ..profile import Profile
from ..textutils import clean_job_title, french_date, norm, truncate
from . import guard

log = logging.getLogger("jobbot.letter")

_SYSTEM = """Tu écris la lettre de motivation d'un étudiant en informatique qui cherche un contrat de type : {contract}.
Style : français simple, naturel et direct, phrases courtes, ton sincère, vouvoiement de l'entreprise.
Interdit : formules pompeuses (« je me permets », « fort de », « dynamique et motivé »), jargon, listes, emojis.

Structure : EXACTEMENT 3 paragraphes courts, séparés par une ligne vide, sans titre, sans « Madame, Monsieur »,
sans formule de politesse finale, sans signature.
1. Qui je suis et ce que je cherche ({goal}) et pourquoi ce poste, avec des mots simples.
   Ne parle QUE de ce type de contrat ({contract}).
2. Ce que j'ai déjà fait : le stage chez Ptitangescrap et 1 ou 2 projets du CV, avec leurs vraies technologies.
3. Ma motivation, ma disponibilité, et l'envie d'échanger avec l'entreprise.

Règles absolues :
- Chaque fait vient du CV maître ci-dessous. Tu n'inventes aucune compétence, expérience, chiffre ou résultat.
- Technologies autorisées (liste complète) : {allowed}. Tu ne cites AUCUNE autre technologie, même si l'offre en parle.
  Tu ne recopies aucun terme technique de l'offre.
- Tu mentionnes le nom de l'entreprise au moins une fois.
- Entre 150 et 210 mots au total."""

_USER = """CV MAÎTRE (seule source de faits autorisée) :
{master}

NOTES DE STYLE DE L'ÉTUDIANT :
{voice}

EXEMPLE DE TON À SUIVRE (ne le recopie pas mot pour mot) :
{example}

OFFRE VISÉE
Poste : {title}
Entreprise : {company}
Lieu : {location}
Extrait (termes techniques masqués) : {excerpt}
{feedback}"""


# --------------------------------------------------------------------------
# Génération
# --------------------------------------------------------------------------
def split_paragraphs(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


def validate_paragraphs(paragraphs: list[str], offer: JobOffer, allowed: set[str], reference: str) -> list[str]:
    problems: list[str] = []
    if len(paragraphs) != 3:
        problems.append(f"{len(paragraphs)} paragraphes au lieu de 3")
    joined = "\n".join(paragraphs)
    words = len(joined.split())
    if not 120 <= words <= 240:
        problems.append(f"{words} mots (attendu : 150 à 210)")
    problems += guard.check_text(joined, allowed, reference)
    company_token = norm(offer.company).split(" ")[0] if offer.company else ""
    if company_token and company_token not in norm(joined):
        problems.append("le nom de l'entreprise n'apparaît pas")
    if re.search(r"madame|monsieur|cordialement|salutations", joined, re.IGNORECASE):
        problems.append("pas de formule d'appel ni de politesse dans les paragraphes")
    return problems


def fallback_paragraphs(template_path: Path, offer: JobOffer) -> list[str]:
    if not template_path.exists():
        raise FileNotFoundError(f"Modèle de lettre introuvable : {template_path}")
    text = template_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    filled = text.format(company=offer.company or "votre entreprise", title=clean_job_title(offer.title))
    return split_paragraphs(filled)


def template_for(template_path: Path, kind: str) -> Path:
    """Modèle de secours propre à la piste : lettre_modele.txt -> lettre_modele_stage.txt pour un stage."""
    if kind == "alternance":
        return template_path
    specific = template_path.with_name(f"{template_path.stem}_{kind}{template_path.suffix}")
    return specific if specific.exists() else template_path


def write_letter(llm: LLMClient | None, offer: JobOffer, master_md: str, profile: Profile,
                 template_path: Path, retries: int = 2) -> tuple[list[str], list[str]]:
    """Retourne (3 paragraphes, flags). Ne lève pas d'erreur LLM : retombe sur le modèle."""
    template_path = template_for(template_path, offer.kind)
    example = "\n\n".join(fallback_paragraphs(template_path, offer))
    if llm is None:
        return fallback_paragraphs(template_path, offer), ["lettre : modèle de secours (IA non utilisée)"]

    voice = profile.raw.get("voice_notes", {})
    voice_text = (voice.get("instructions") if isinstance(voice, dict) else str(voice)) or ""
    allowed = guard.allowed_tech(master_md, profile.facts_text())
    reference = master_md + "\n" + profile.facts_text()
    excerpt = guard.redact_unknown_tech(truncate(offer.description, 1200), allowed)
    system = _SYSTEM.format(allowed=", ".join(guard.display_names(allowed)) or "aucune",
                            contract=profile.contract_label, goal=profile.search_goal)

    feedback = ""
    for attempt in range(retries + 1):
        prompt = _USER.format(
            master=master_md, voice=truncate(str(voice_text), 900), example=example,
            title=clean_job_title(offer.title), company=offer.company,
            location=offer.location, excerpt=excerpt, feedback=feedback,
        )
        try:
            text = llm.complete(prompt, system=system, max_tokens=1200, temperature=0.5)
        except LLMError as exc:
            log.warning("Lettre : LLM indisponible (%s)", exc)
            return fallback_paragraphs(template_path, offer), ["lettre : modèle de secours (LLM indisponible)"]
        paragraphs = split_paragraphs(text)
        problems = validate_paragraphs(paragraphs, offer, allowed, reference)
        if not problems:
            return paragraphs, []
        log.info("Lettre refusée (essai %d) : %s", attempt + 1, "; ".join(problems))
        feedback = "\nTA RÉPONSE PRÉCÉDENTE A ÉTÉ REFUSÉE : " + "; ".join(problems) + ". Corrige ces points."
    return fallback_paragraphs(template_path, offer), ["lettre : modèle de secours (le texte généré ne respectait pas les règles)"]


# --------------------------------------------------------------------------
# Mise en page
# --------------------------------------------------------------------------
LETTER_CSS = """
@page { size: A4; margin: 0; }
:root { --fs: 11.5pt; --gap: 1; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body { font-family: Calibri, "Segoe UI", "Liberation Sans", Arial, Helvetica, sans-serif;
       font-size: var(--fs); line-height: 1.45; color: #111; }
.page { width: 210mm; padding: 20mm 22mm; }
.page.fixed { height: 296mm; overflow: hidden; }
.sender { line-height: 1.35; }
.sender .name { font-weight: 700; font-size: calc(var(--fs) * 1.15); }
.meta { color: #333; }
.date { text-align: right; margin: calc(14px * var(--gap)) 0 calc(10px * var(--gap)); }
.recipient { margin-bottom: calc(16px * var(--gap)); }
.subject { font-weight: 700; margin-bottom: calc(14px * var(--gap)); }
p { margin: 0 0 calc(10px * var(--gap)); text-align: justify; }
.closing { margin-top: calc(14px * var(--gap)); }
.signature { margin-top: calc(18px * var(--gap)); font-weight: 700; }
"""


GREETING = "Madame, Monsieur,"
CLOSING = "Dans l’attente de votre retour, je vous adresse mes cordiales salutations."


def letter_plain_text(paragraphs: list[str], profile: Profile) -> str:
    """Lettre complète en texte brut, prête à coller dans un champ « message » de formulaire."""
    return "\n\n".join([GREETING, *paragraphs, CLOSING, profile.full_name]) + "\n"


def render_letter_html(offer: JobOffer, profile: Profile, paragraphs: list[str], today: date | None = None) -> str:
    today = today or date.today()
    e = html.escape
    address = " ".join(x for x in (profile.postal_code, profile.city) if x)
    contact = " | ".join(x for x in (profile.phone, profile.email) if x)
    if offer.kind == "stage":
        title = clean_job_title(offer.title) or "stage"
        subject = f"candidature - {title}" if "stage" in norm(title) else f"candidature pour un stage - {title}"
    else:
        title = clean_job_title(offer.title) or "alternance"
        subject = f"candidature - {title}" if "alternan" in norm(title) else f"candidature en alternance - {title}"
    body = "".join(f"<p>{e(p)}</p>" for p in paragraphs)
    recipient = f"Service recrutement<br>{e(offer.company)}" if offer.company else "Service recrutement"
    return (
        f'<!doctype html><html lang="fr"><head><meta charset="utf-8">'
        f"<title>Lettre de motivation - {e(profile.full_name)}</title><style>{LETTER_CSS}</style></head><body>"
        f'<div class="page">'
        f'<div class="sender"><div class="name">{e(profile.full_name)}</div>'
        f'<div class="meta">{e(address)}</div><div class="meta">{e(contact)}</div></div>'
        f'<div class="date">{e(profile.city or "")}, le {french_date(today)}</div>'
        f'<div class="recipient">{recipient}</div>'
        f'<div class="subject">Objet : {e(subject)}</div>'
        f"<p>{GREETING}</p>{body}"
        f'<div class="closing">{CLOSING}</div>'
        f'<div class="signature">{e(profile.full_name)}</div>'
        f"</div></body></html>"
    )
