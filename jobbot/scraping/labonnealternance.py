"""La bonne alternance : API officielle de l'État (api.apprentissage.beta.gouv.fr).

Elle regroupe les offres d'alternance de La bonne alternance, de France Travail et de sites partenaires.
Accès gratuit : crée un compte sur https://api.apprentissage.beta.gouv.fr/fr/compte/profil, génère une
clé d'API, puis copie-la dans `.env` :

    LBA_API_KEY=...

Une seule requête : codes métier ROME `sites.labonnealternance.romes` (M1805 = études et développement
informatique) dans les départements d'Île-de-France.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Iterator

from ..models import JobOffer
from ..textutils import canonical_key
from .api import ApiScraper
from .common import IsKnown

log = logging.getLogger("jobbot.scraping")

SEARCH_URL = "https://api.apprentissage.beta.gouv.fr/api/job/v1/search"
IDF_DEPARTEMENTS = ["75", "77", "78", "91", "92", "93", "94", "95"]
HELP = "Crée un compte gratuit sur https://api.apprentissage.beta.gouv.fr/fr/compte/profil et génère une clé."


class LaBonneAlternanceScraper(ApiScraper):
    name = "labonnealternance"

    def search(self, queries: list[str], locations: list[str], max_results: int,
               is_known: IsKnown) -> Iterator[JobOffer]:
        key = self.credential("LBA_API_KEY", HELP)
        params: list[tuple[str, str]] = [("romes", ",".join(self.config.get("romes") or ["M1805"]))]
        params += [("departements", d) for d in (self.config.get("departements") or IDF_DEPARTEMENTS)]
        if self.config.get("target_diploma_level"):
            params.append(("target_diploma_level", str(self.config["target_diploma_level"])))
        log.info("[%s] recherche : %s", self.name, params)
        response = self.http.get(SEARCH_URL, params=params, headers=self.headers(key), timeout=self.timeout)
        response.raise_for_status()
        produced, seen = 0, set()
        for item in (response.json() or {}).get("jobs", []):
            offer = to_offer(item)
            if not offer.url:
                continue
            k = canonical_key(offer.url)
            if k in seen or is_known(offer.url):
                continue
            seen.add(k)
            produced += 1
            yield offer
            if produced >= max_results:
                return


def _french_date(iso: str | None) -> str:
    try:
        return date.fromisoformat((iso or "")[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return ""


def to_offer(item: dict[str, Any]) -> JobOffer:
    workplace = item.get("workplace") or {}
    contract = item.get("contract") or {}
    offer = item.get("offer") or {}
    types = ", ".join(contract.get("type") or []) or "Apprentissage"
    details = []
    if start := _french_date(contract.get("start")):
        details.append(f"Début du contrat : {start}")
    if contract.get("duration"):
        details.append(f"Durée du contrat : {contract['duration']} mois")
    if offer.get("desired_skills"):
        details.append("Compétences attendues : " + ", ".join(offer["desired_skills"]))
    description = "\n\n".join(x for x in [offer.get("description", ""), "\n".join(details)] if x)
    return JobOffer(
        url=(item.get("apply") or {}).get("url", ""),
        source="labonnealternance",
        title=offer.get("title", ""),
        company=workplace.get("name") or workplace.get("brand") or workplace.get("legal_name") or "",
        location=(workplace.get("location") or {}).get("address", ""),
        contract=f"Alternance ({types})",
        description=description,
        posted_at=(((offer.get("publication") or {}).get("creation")) or "")[:10],
    )
