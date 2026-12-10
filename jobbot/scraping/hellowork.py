"""HelloWork : page de résultats rendue par le navigateur, liens d'annonces repérés par le motif de l'URL.

L'URL de recherche est configurable dans config/search.yaml (clé `hellowork.search_url`).
"""

from __future__ import annotations

import re

from .base import PlaywrightScraper


class HelloWorkScraper(PlaywrightScraper):
    name = "hellowork"
    link_regex = re.compile(r"hellowork\.com/fr-fr/emplois/\d+\.html")
    search_url_template = "https://www.hellowork.com/fr-fr/emploi/recherche.html?k={query}&l={location}&c=Alternance"
