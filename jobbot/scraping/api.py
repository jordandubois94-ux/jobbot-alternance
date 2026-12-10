"""Base des sources par API officielle (France Travail, La bonne alternance).

Pas de navigateur ni de page à lire : l'API renvoie directement des offres complètes.
Les identifiants viennent du fichier `.env` ; s'ils manquent, la source s'arrête avec un message clair.
"""

from __future__ import annotations

import os
from typing import Any

import requests

from ..settings import ConfigError
from .base import Scraper
from .common import USER_AGENT


class ApiScraper(Scraper):
    kinds = ("alternance",)         # ces API ne publient que des offres en alternance
    timeout = 30

    def __init__(self, config: dict[str, Any], *, headless: bool = True, http: Any = None):
        super().__init__(config, headless=headless)
        self.http = http or requests.Session()

    @staticmethod
    def credential(name: str, help_text: str) -> str:
        value = os.environ.get(name, "").strip()
        if not value:
            raise ConfigError(f"{name} absent du fichier .env. {help_text}")
        return value

    def fetch_one(self, url: str):
        return None                 # `add <url>` passe par le lecteur de page générique

    @staticmethod
    def headers(token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": USER_AGENT}
