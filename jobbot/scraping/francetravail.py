"""France Travail : API officielle « Offres d'emploi v2 » (francetravail.io).

Accès gratuit : crée une application sur https://francetravail.io, abonne-la à l'API « Offres d'emploi v2 »,
puis copie son identifiant et sa clé secrète dans `.env` :

    FRANCE_TRAVAIL_CLIENT_ID=...
    FRANCE_TRAVAIL_CLIENT_SECRET=...

Une recherche par mot-clé de `sites.francetravail.keywords` (config/search.yaml), en Île-de-France
(région 11), offres publiées depuis `published_since_days` jours. Seules les offres marquées
« alternance » par France Travail sont gardées.
"""

from __future__ import annotations

import logging
from typing import Any, Iterator

from ..models import JobOffer
from ..textutils import canonical_key
from .api import ApiScraper
from .common import IsKnown

log = logging.getLogger("jobbot.scraping")

TOKEN_URL = "https://entreprise.francetravail.fr/connexion/oauth2/access_token"
SEARCH_URL = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
OFFER_PAGE = "https://candidat.francetravail.fr/offres/recherche/detail/{id}"
SCOPE = "api_offresdemploiv2 o2dsoffre"
DEFAULT_KEYWORDS = ["developpeur web", "developpeur full stack", "developpeur front", "developpeur php"]
HELP = "Crée une application gratuite sur https://francetravail.io (API « Offres d'emploi v2 »)."


class FranceTravailScraper(ApiScraper):
    name = "francetravail"

    def _token(self) -> str:
        client_id = self.credential("FRANCE_TRAVAIL_CLIENT_ID", HELP)
        secret = self.credential("FRANCE_TRAVAIL_CLIENT_SECRET", HELP)
        response = self.http.post(TOKEN_URL, params={"realm": "/partenaire"}, timeout=self.timeout, data={
            "grant_type": "client_credentials", "client_id": client_id, "client_secret": secret, "scope": SCOPE,
        })
        response.raise_for_status()
        return response.json()["access_token"]

    def search(self, queries: list[str], locations: list[str], max_results: int,
               is_known: IsKnown) -> Iterator[JobOffer]:
        token = self._token()
        produced, seen = 0, set()
        for keyword in self.config.get("keywords") or DEFAULT_KEYWORDS:
            params = {"motsCles": keyword, "region": str(self.config.get("region", "11")),
                      "publieeDepuis": str(self.config.get("published_since_days", 14)),
                      "range": "0-149", "sort": "1"}
            log.info("[%s] recherche : %s", self.name, params)
            response = self.http.get(SEARCH_URL, params=params, headers=self.headers(token), timeout=self.timeout)
            if response.status_code == 204:          # aucune offre
                continue
            response.raise_for_status()
            for item in (response.json() or {}).get("resultats", []):
                if not item.get("alternance"):
                    continue
                offer = to_offer(item)
                key = canonical_key(offer.url)
                if key in seen or is_known(offer.url):
                    continue
                seen.add(key)
                produced += 1
                yield offer
                if produced >= max_results:
                    return


def to_offer(item: dict[str, Any]) -> JobOffer:
    contact = item.get("contact") or {}
    origin = item.get("origineOffre") or {}
    contract = " — ".join(x for x in (item.get("natureContrat"), item.get("typeContratLibelle")) if x)
    return JobOffer(
        url=OFFER_PAGE.format(id=item["id"]),
        source="francetravail",
        title=item.get("intitule", ""),
        company=(item.get("entreprise") or {}).get("nom", ""),
        location=(item.get("lieuTravail") or {}).get("libelle", ""),
        contract=contract,
        description=item.get("description", ""),
        posted_at=(item.get("dateCreation") or "")[:10],
        apply_url=contact.get("urlPostulation") or origin.get("urlOrigine") or "",
    )
