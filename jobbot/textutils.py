"""Petits utilitaires de texte partagés (normalisation, slugs, clés d'URL, dates)."""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from urllib.parse import parse_qs, urlparse

_MONTHS_FR = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)


def norm(text: str | None) -> str:
    """Minuscules, sans accents, apostrophes droites, espaces compactés.

    Toutes les règles de filtrage s'écrivent sur ce texte normalisé : plus
    besoin de gérer « é / è / ’ / espace insécable » dans chaque expression.
    """
    text = (text or "").replace("œ", "oe").replace("Œ", "oe").replace("æ", "ae")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    for src, dst in (("’", "'"), ("‘", "'"), ("`", "'"), ("\u00a0", " "), ("–", "-"), ("—", "-")):
        text = text.replace(src, dst)
    return re.sub(r"\s+", " ", text).strip()


def slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", norm(text)).strip("-")
    return slug[:max_len].strip("-")


def truncate(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clean_job_title(title: str) -> str:
    """Retire les mentions « (H/F) », « F/H », « - Alternance »… d'un intitulé."""
    cleaned = re.sub(r"\(?\b[hfx]\s*/\s*[hfx]\b\)?", "", title or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip(" -–—|,")


def french_date(day: date) -> str:
    prefix = "1er" if day.day == 1 else str(day.day)
    return f"{prefix} {_MONTHS_FR[day.month - 1]} {day.year}"


def canonical_key(url: str) -> str:
    """Identité stable d'une offre : la même annonce sous plusieurs URL donne la même clé."""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    if "linkedin.com" in host:
        match = re.search(r"/jobs/view/(?:[^/?#]*-)?(\d{6,})", path)
        if match:
            return f"linkedin:{match.group(1)}"
        job_id = (parse_qs(parsed.query).get("currentJobId") or [None])[0]
        if job_id:
            return f"linkedin:{job_id}"
    if "hellowork.com" in host:
        match = re.search(r"/emplois/(\d+)", path)
        if match:
            return f"hellowork:{match.group(1)}"
    if "welcometothejungle.com" in host:
        match = re.search(r"/companies/([^/]+)/jobs/([^/?#]+)", path)
        if match:
            return f"wttj:{match.group(1)}/{match.group(2)}"
    return f"{host}{path}"
