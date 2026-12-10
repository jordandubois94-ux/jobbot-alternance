"""Outils communs aux scrapers : lecture du HTML, JSON-LD « JobPosting », pauses polies."""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any, Callable, Iterator

from bs4 import BeautifulSoup

from ..models import JobOffer

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

IsKnown = Callable[[str], bool]


def polite_sleep(low: float = 1.2, high: float = 2.8) -> None:
    """Petite pause aléatoire entre deux requêtes (évite de se faire bloquer)."""
    time.sleep(random.uniform(low, high))


def html_to_text(html: str) -> str:
    """HTML d'une description -> texte lisible (puces et sauts de ligne conservés)."""
    soup = BeautifulSoup(html or "", "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert_before("\n- ")
    for block in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "tr"]):
        block.append("\n")
    text = soup.get_text()          # sans séparateur : les retours à la ligne sont déjà posés
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _iter_json_nodes(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for child in node.get("@graph", []) or []:
            yield from _iter_json_nodes(child)
    elif isinstance(node, list):
        for child in node:
            yield from _iter_json_nodes(child)


def _location_text(posting: dict[str, Any]) -> str:
    parts: list[str] = []
    for loc in _as_list(posting.get("jobLocation")):
        address = loc.get("address", {}) if isinstance(loc, dict) else {}
        if isinstance(address, dict):
            bits = [address.get("addressLocality"), address.get("postalCode"),
                    address.get("addressRegion"), address.get("addressCountry") if isinstance(address.get("addressCountry"), str) else None]
            parts.append(", ".join(str(b) for b in bits if b))
        elif isinstance(address, str):
            parts.append(address)
    return " ; ".join(p for p in parts if p)


def parse_jsonld_job(html: str, url: str, source: str) -> JobOffer | None:
    """Lit le bloc JSON-LD `JobPosting` d'une page d'annonce (HelloWork et beaucoup de sites carrière en publient un)."""
    soup = BeautifulSoup(html or "", "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iter_json_nodes(data):
            node_type = node.get("@type")
            types = node_type if isinstance(node_type, list) else [node_type]
            if "JobPosting" not in types:
                continue
            org = node.get("hiringOrganization")
            company = org.get("name", "") if isinstance(org, dict) else str(org or "")
            employment = " ".join(str(x) for x in _as_list(node.get("employmentType")))
            return JobOffer(
                url=url, source=source,
                title=str(node.get("title", "")).strip(),
                company=str(company).strip(),
                location=_location_text(node),
                contract=employment,
                description=html_to_text(str(node.get("description", ""))),
                posted_at=str(node.get("datePosted", ""))[:10],
            )
    return None


def parse_generic_page(html: str, url: str, source: str) -> JobOffer:
    """Dernier recours : titre = <h1> / og:title, description = texte de la page."""
    soup = BeautifulSoup(html or "", "html.parser")
    h1 = soup.find("h1")
    og = soup.find("meta", property="og:title")
    title = (h1.get_text(" ", strip=True) if h1 else "") or (og.get("content", "") if og else "")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    return JobOffer(url=url, source=source, title=title.strip(), description=html_to_text(str(soup.body or soup)))
