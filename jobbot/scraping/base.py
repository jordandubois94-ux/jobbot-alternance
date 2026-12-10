"""Interface commune des scrapers et scraper basé sur Playwright (pages rendues par JavaScript)."""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from typing import Any, Iterator
from urllib.parse import quote_plus

from playwright.sync_api import Page, sync_playwright

from ..models import JobOffer
from ..textutils import canonical_key
from .common import USER_AGENT, IsKnown, parse_generic_page, parse_jsonld_job

log = logging.getLogger("jobbot.scraping")

CONSENT_SELECTORS = (
    "#didomi-notice-agree-button", "#hw-cc-notice-accept-btn", "#axeptio_btn_acceptAll",
    "button#onetrust-accept-btn-handler", "button:has-text('Tout accepter')",
    "button:has-text('Accepter et fermer')", "button:has-text('Accept all')",
    "button:has-text('J’accepte')", "button:has-text('Accepter')",
)


class Scraper(ABC):
    """Un scraper produit des offres COMPLÈTES (description incluse), déjà dédoublonnées."""

    name = "base"
    kinds: tuple[str, ...] = ("alternance", "stage")     # pistes que cette source sait chercher

    def __init__(self, config: dict[str, Any], *, headless: bool = True):
        self.config = config            # section de config/search.yaml propre à ce site
        self.headless = headless

    def supports(self, kind: str) -> bool:
        return kind in self.kinds

    @abstractmethod
    def search(self, queries: list[str], locations: list[str], max_results: int,
               is_known: IsKnown) -> Iterator[JobOffer]:
        ...

    @abstractmethod
    def fetch_one(self, url: str) -> JobOffer | None:
        """Récupère une seule offre à partir de son URL (commande `add`)."""


class PlaywrightScraper(Scraper):
    """Scraper générique : liste de résultats -> liens d'annonces -> JSON-LD de chaque annonce.

    On repère les annonces par le MOTIF DE LEUR URL (`link_regex`) et non par des classes CSS :
    c'est ce qui change le moins souvent d'une refonte de site à l'autre.
    """

    link_regex: re.Pattern[str]
    search_url_template: str = ""
    settle_ms = 2500
    scroll_rounds = 4

    def build_search_urls(self, queries: list[str], locations: list[str]) -> list[str]:
        template = self.config.get("search_url") or self.search_url_template
        return [template.format(query=quote_plus(q), location=quote_plus(loc))
                for q in queries for loc in locations]

    # ---- Navigation ------------------------------------------------------
    @staticmethod
    def _accept_cookies(page: Page) -> None:
        for selector in CONSENT_SELECTORS:
            try:
                button = page.locator(selector).first
                if button.is_visible(timeout=400):
                    button.click()
                    page.wait_for_timeout(300)
                    return
            except Exception:
                continue

    def _open(self, page: Page, url: str) -> None:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(self.settle_ms)
        self._accept_cookies(page)

    def _collect_links(self, page: Page) -> list[str]:
        for _ in range(self.scroll_rounds):
            page.mouse.wheel(0, 4000)
            page.wait_for_timeout(700)
        hrefs: list[str] = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
        links, seen = [], set()
        for href in hrefs:
            if self.link_regex.search(href):
                clean = href.split("#")[0]
                key = canonical_key(clean)
                if key not in seen:
                    seen.add(key)
                    links.append(clean)
        return links

    def _read_offer(self, page: Page, url: str) -> JobOffer | None:
        try:
            self._open(page, url)
        except Exception as exc:
            log.warning("[%s] page illisible %s (%s)", self.name, url, exc)
            return None
        html = page.content()
        offer = parse_jsonld_job(html, url, self.name)
        if offer is None or not offer.title:
            offer = parse_generic_page(html, url, self.name)
            offer.flags.append("annonce lue sans données structurées : vérifie titre et entreprise")
        offer.url = url
        offer.company = offer.company or self.company_from_url(url)
        return offer

    def company_from_url(self, url: str) -> str:
        return ""

    # ---- API ---------------------------------------------------------------
    def search(self, queries: list[str], locations: list[str], max_results: int,
               is_known: IsKnown) -> Iterator[JobOffer]:
        produced = 0
        seen: set[str] = set()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self.headless)
            context = browser.new_context(locale="fr-FR", user_agent=USER_AGENT,
                                          viewport={"width": 1366, "height": 900})
            page = context.new_page()
            try:
                for search_url in self.build_search_urls(queries, locations):
                    log.info("[%s] recherche : %s", self.name, search_url)
                    try:
                        self._open(page, search_url)
                        links = self._collect_links(page)
                    except Exception as exc:
                        log.warning("[%s] recherche impossible (%s)", self.name, exc)
                        continue
                    log.info("[%s] %d liens d'annonces trouvés", self.name, len(links))
                    for link in links:
                        key = canonical_key(link)
                        if key in seen or is_known(link):
                            continue
                        seen.add(key)
                        offer = self._read_offer(page, link)
                        if offer:
                            produced += 1
                            yield offer
                        if produced >= max_results:
                            return
            finally:
                context.close()
                browser.close()

    def fetch_one(self, url: str) -> JobOffer | None:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self.headless)
            context = browser.new_context(locale="fr-FR", user_agent=USER_AGENT)
            try:
                return self._read_offer(context.new_page(), url)
            finally:
                context.close()
                browser.close()
