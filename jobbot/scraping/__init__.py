"""Scraping des sites d'emploi. Chaque scraper renvoie des JobOffer complets."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from ..settings import ConfigError
from .base import PlaywrightScraper, Scraper
from .francetravail import FranceTravailScraper
from .hellowork import HelloWorkScraper
from .labonnealternance import LaBonneAlternanceScraper
from .linkedin import LinkedInScraper
from .linkedin_email import LinkedInEmailScraper


class GenericScraper(PlaywrightScraper):
    """Pour `add <url>` sur un site inconnu : lit le JSON-LD ou, à défaut, le texte de la page."""

    name = "web"
    link_regex = re.compile(r"^$")

    def search(self, *args: Any, **kwargs: Any):  # pragma: no cover - jamais utilisé en recherche
        return iter(())


SCRAPERS: dict[str, type[Scraper]] = {
    "francetravail": FranceTravailScraper,
    "labonnealternance": LaBonneAlternanceScraper,
    "linkedin_alertes": LinkedInEmailScraper,
    "linkedin": LinkedInScraper,
    "hellowork": HelloWorkScraper,
}


def build_scrapers(names: list[str], search_config: dict[str, Any], *, headless: bool = True) -> list[Scraper]:
    unknown = [n for n in names if n not in SCRAPERS]
    if unknown:
        raise ConfigError(f"Source inconnue : {', '.join(unknown)} (disponibles : {', '.join(SCRAPERS)})")
    site_configs = search_config.get("sites", {}) or {}
    return [SCRAPERS[n](site_configs.get(n, {}) or {}, headless=headless) for n in names]


def scraper_for_url(url: str, search_config: dict[str, Any], *, headless: bool = True) -> Scraper:
    host = (urlparse(url).hostname or "").lower()
    site_configs = search_config.get("sites", {}) or {}
    for name, host_part in (("linkedin", "linkedin.com"), ("hellowork", "hellowork.com")):
        if host_part in host:
            return SCRAPERS[name](site_configs.get(name, {}) or {}, headless=headless)
    return GenericScraper({}, headless=headless)
