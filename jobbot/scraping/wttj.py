"""Welcome to the Jungle : recherche par page rendue + JSON-LD de chaque annonce.

L'URL de recherche est configurable dans config/search.yaml (clé `wttj.search_url`) :
si WTTJ change ses paramètres de filtre, tu corriges l'URL sans toucher au code.
"""

from __future__ import annotations

import re

from .base import PlaywrightScraper


class WTTJScraper(PlaywrightScraper):
    name = "wttj"
    link_regex = re.compile(r"welcometothejungle\.com/(?:fr|en)/companies/[^/]+/jobs/[^/?#]+")
    search_url_template = (
        "https://www.welcometothejungle.com/fr/jobs?query={query}"
        "&refinementList%5Bcontract_type%5D%5B%5D=apprenticeship&aroundQuery={location}"
    )

    def company_from_url(self, url: str) -> str:
        match = re.search(r"/companies/([^/]+)/", url)
        return match.group(1).replace("-", " ").title() if match else ""
