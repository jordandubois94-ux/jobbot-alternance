"""Seconde lecture de l'offre par le LLM : un droit de VETO, jamais d'acceptation.

Les règles déterministes (rules.py) décident d'abord. Le LLM relit ensuite les offres
retenues pour repérer ce que les regex peuvent rater (annonce d'école déguisée, niveau
exigé formulé bizarrement, rythme écrit en toutes lettres…).

Garde-fou anti-hallucination : un veto n'est appliqué que si le modèle fournit une
`evidence` (citation courte) qui existe réellement dans le texte de l'annonce.
Sinon on ignore son avis. Si le LLM est indisponible, l'offre reste retenue avec un
point d'attention « non vérifiée par l'IA ».
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from ..llm import LLMClient, LLMError
from ..models import JobOffer
from ..textutils import norm, truncate

log = logging.getLogger("jobbot.ai_review")

_PROMPT = """Tu vérifies une offre d'alternance pour un étudiant. Analyse UNIQUEMENT le texte ci-dessous.

Profil recherché : alternance développeur web / full-stack, niveau Bac+3, rythme 2 semaines en entreprise / 1 semaine en cours, en Île-de-France.

OFFRE
Titre : {title}
Entreprise : {company}
Lieu : {location}
Texte : {description}

Réponds UNIQUEMENT avec ce JSON :
{{"school_or_cfa_ad": true|false,
  "min_level": "bac+2"|"bac+3"|"bac+4"|"bac+5"|"inconnu",
  "contract": "alternance"|"stage"|"cdi"|"cdd"|"autre",
  "rhythm": "2s/1s"|"autre"|"inconnu",
  "evidence": "citation COURTE et EXACTE copiée du texte qui justifie ton avis (vide si rien à signaler)"}}

Définitions : school_or_cfa_ad = true si l'annonce est publiée par une école, un CFA ou un organisme de formation
pour recruter des étudiants (et non par une entreprise qui embauche un alternant).
min_level = niveau MINIMUM accepté (si « Bac+3 à Bac+5 » alors bac+3)."""


@dataclass
class AIVerdict:
    veto: bool
    reason: str = ""
    checked: bool = True


def review_offer(llm: LLMClient, offer: JobOffer) -> AIVerdict:
    prompt = _PROMPT.format(
        title=offer.title, company=offer.company, location=offer.location,
        description=truncate(offer.description, 2200),
    )
    try:
        data = llm.complete_json(prompt, max_tokens=500)
    except LLMError as exc:
        log.warning("Contre-vérification IA indisponible : %s", exc)
        return AIVerdict(False, checked=False)
    if not isinstance(data, dict):
        return AIVerdict(False, checked=False)

    evidence = norm(str(data.get("evidence", "")))
    haystack = norm(f"{offer.title} {offer.description}")
    if len(evidence) < 8 or evidence not in haystack:
        # Pas de preuve vérifiable dans le texte : on ne fait pas confiance au modèle.
        return AIVerdict(False)

    if data.get("school_or_cfa_ad") is True:
        return AIVerdict(True, "IA : annonce d'école / CFA")
    if str(data.get("min_level", "")).lower() in ("bac+4", "bac+5"):
        return AIVerdict(True, f"IA : niveau {data['min_level']} minimum")
    if str(data.get("contract", "")).lower() in ("stage", "cdi", "cdd"):
        return AIVerdict(True, f"IA : contrat {data['contract']}")
    if str(data.get("rhythm", "")).lower() == "autre":
        return AIVerdict(True, "IA : rythme d'alternance incompatible")
    return AIVerdict(False)
