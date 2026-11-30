"""LinkedIn en mode « invité » : API publique des offres, sans connexion ni navigateur.

C'est l'approche la plus légère et la moins risquée pour le compte : on lit seulement les
pages publiques d'offres. La connexion à LinkedIn n'est nécessaire qu'à l'ÉTAPE 4
(dépôt de candidature), voir submission/linkedin_auth.py.

LinkedIn limite fortement les requêtes automatisées : en cas de réponse 429/999, le
scraper s'arrête proprement pour cette session. Garde un volume raisonnable.
"""

from __future__ import annotations

import logging
import re
from html import unescape
from typing import Any, Iterator
from urllib.parse import unquote

import requests
from bs4 import BeautifulSoup

from ..models import JobOffer
from ..textutils import canonical_key
from .base import Scraper
from .common import USER_AGENT, IsKnown, html_to_text, polite_sleep

log = logging.getLogger("jobbot.scraping.linkedin")

SEARCH_API = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
DETAIL_API = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
BLOCKED_CODES = (429, 999)


def _text(node: Any) -> str:
    return node.get_text(" ", strip=True) if node else ""


def parse_search_cards(html: str) -> list[JobOffer]:
    """Cartes de résultats (fragment HTML de l'API invité) -> offres sans description."""
    soup = BeautifulSoup(html or "", "html.parser")
    offers: list[JobOffer] = []
    for li in soup.find_all("li"):
        link = li.select_one("a.base-card__full-link, a[href*='/jobs/view/']")
        if not link or not link.get("href"):
            continue
        time_tag = li.find("time")
        offers.append(JobOffer(
            url=link["href"].split("?")[0], source="linkedin",
            title=_text(li.select_one(".base-search-card__title")) or _text(link),
            company=_text(li.select_one(".base-search-card__subtitle")),
            location=_text(li.select_one(".job-search-card__location")),
            posted_at=(time_tag.get("datetime", "") if time_tag else ""),
        ))
    return offers


def parse_detail(html: str, offer: JobOffer) -> JobOffer:
    """Complète une offre avec la page de détail invité (description, contrat, lien externe)."""
    soup = BeautifulSoup(html or "", "html.parser")
    description = soup.select_one(".show-more-less-html__markup, .description__text")
    if description:
        offer.description = html_to_text(str(description))
    offer.title = _text(soup.select_one(".top-card-layout__title, h2.topcard__title")) or offer.title
    offer.company = _text(soup.select_one(".topcard__org-name-link, a.topcard__org-name-link")) or offer.company
    offer.location = _text(soup.select_one(".topcard__flavor--bullet")) or offer.location
    for item in soup.select("li.description__job-criteria-item"):
        header = _text(item.select_one(".description__job-criteria-subheader")).lower()
        if "emploi" in header or "employment" in header or "contrat" in header:
            offer.contract = _text(item.select_one(".description__job-criteria-text"))
    offer.apply_url = extract_external_apply_url(html) or offer.apply_url
    return offer


def extract_external_apply_url(html: str) -> str:
    """URL de candidature sur le site de l'entreprise (cachée dans un commentaire HTML)."""
    match = re.search(r'id="applyUrl"[^>]*><!--"?(https?://[^"<]+)', html or "")
    if not match:
        return ""
    decoded = unescape(match.group(1))
    param = re.search(r"[?&]url=([^&]+)", decoded)
    return unquote(param.group(1)) if param else decoded


class LinkedInScraper(Scraper):
    name = "linkedin"

    def __init__(self, config: dict[str, Any], *, headless: bool = True):
        super().__init__(config, headless=headless)
        self.pages = int(config.get("pages", 2))
        self.max_age_days = int(config.get("max_age_days", 14))
        # Filtre « type d'emploi » de LinkedIn (f_JT) : I = stage, F = temps plein, C = contrat…
        self.job_type = str(config.get("job_type", "") or "")

    def _session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"})
        return session

    def search(self, queries: list[str], locations: list[str], max_results: int,
               is_known: IsKnown) -> Iterator[JobOffer]:
        session = self._session()
        seen: set[str] = set()
        produced = 0
        for query in queries:
            for location in locations:
                for page_index in range(self.pages):
                    params = {"keywords": query, "location": location,
                              "f_TPR": f"r{self.max_age_days * 86400}", "start": page_index * 25}
                    if self.job_type:
                        params["f_JT"] = self.job_type
                    try:
                        response = session.get(SEARCH_API, params=params, timeout=20)
                    except requests.RequestException as exc:
                        log.warning("LinkedIn injoignable (%s)", exc)
                        return
                    if response.status_code in BLOCKED_CODES:
                        log.warning("LinkedIn limite les requêtes (HTTP %s) : arrêt pour cette session.",
                                    response.status_code)
                        return
                    cards = parse_search_cards(response.text) if response.status_code == 200 else []
                    if not cards:
                        break
                    for card in cards:
                        key = canonical_key(card.url)
                        if key in seen or is_known(card.url):
                            continue
                        seen.add(key)
                        offer = self._fetch_detail(session, card)
                        if offer:
                            produced += 1
                            yield offer
                        if produced >= max_results:
                            return
                    polite_sleep()

    def _fetch_detail(self, session: requests.Session, offer: JobOffer) -> JobOffer | None:
        match = re.search(r"(\d{6,})", canonical_key(offer.url))
        if not match:
            return offer
        polite_sleep(0.8, 1.8)
        try:
            response = session.get(DETAIL_API.format(job_id=match.group(1)), timeout=20)
        except requests.RequestException as exc:
            log.warning("Détail LinkedIn illisible (%s)", exc)
            return None
        if response.status_code in BLOCKED_CODES:
            log.warning("LinkedIn limite les requêtes (HTTP %s).", response.status_code)
            return None
        if response.status_code != 200:
            return None
        return parse_detail(response.text, offer)

    def fetch_one(self, url: str) -> JobOffer | None:
        return self._fetch_detail(self._session(), JobOffer(url=url, source="linkedin"))


def resolve_external_apply_url(url: str) -> str:
    """Pour une offre LinkedIn : lien direct vers le site de l'entreprise, sans se connecter."""
    scraper = LinkedInScraper({})
    offer = scraper._fetch_detail(scraper._session(), JobOffer(url=url, source="linkedin"))
    return offer.apply_url if offer else ""
