"""LinkedIn par e-mail : lit les alertes emploi LinkedIn reçues dans Gmail (IMAP, lecture seule).

Pas de lecture du site LinkedIn : c'est LinkedIn qui t'envoie les offres. Le bot lit les e-mails de
`jobalerts-noreply@linkedin.com` / `jobs-noreply@linkedin.com` des `days` derniers jours, sans les marquer
comme lus, et en extrait titre, entreprise, lieu et lien de chaque offre.

Configuration dans `.env` :

    GMAIL_ADDRESS=ton.adresse@gmail.com
    GMAIL_APP_PASSWORD=xxxx xxxx xxxx xxxx      (mot de passe d'application Google, pas ton vrai mot de passe)

Limite : l'e-mail ne contient pas la description de l'offre. Les filtres ne voient que le titre, l'entreprise
et le lieu : une offre dont le titre ne dit ni « alternance » ni « stage » est écartée.
"""

from __future__ import annotations

import email
import imaplib
import logging
import os
import re
from email import policy
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterator

from ..models import JobOffer
from ..settings import ConfigError
from ..textutils import canonical_key
from .base import Scraper
from .common import IsKnown

log = logging.getLogger("jobbot.scraping")

SENDERS = ("jobalerts-noreply@linkedin.com", "jobs-noreply@linkedin.com")
HELP = ("Ajoute GMAIL_ADDRESS et GMAIL_APP_PASSWORD dans .env (mot de passe d'application Google : "
        "https://myaccount.google.com/apppasswords, validation en 2 étapes requise).")
FLAG = "description non disponible (alerte e-mail LinkedIn) : lis l'offre sur LinkedIn avant d'envoyer"

_SEPARATOR = re.compile(r"\n-{20,}\n")
_VIEW_LINE = re.compile(r"^Voir l[’']offre d[’']emploi\s*:\s*(\S+)", re.MULTILINE)
_JOB_ID = re.compile(r"/jobs/view/(\d+)")
_NOISE = re.compile(r"recrute activement|^postulez|candidature simplifiée|^\d+\s+(?:relations?|anciens?)|"
                    r"^promu|^salaire|https?://", re.IGNORECASE)


def parse_alert_email(text: str, received: str) -> list[JobOffer]:
    """Offres d'un e-mail LinkedIn (partie texte). Chaque bloc : titre, entreprise, lieu, « Voir l'offre »."""
    offers = []
    for block in _SEPARATOR.split(text.replace("\r\n", "\n")):
        match = _VIEW_LINE.search(block)
        job_id = _JOB_ID.search(match.group(1)) if match else None
        if not job_id:
            continue
        # Le dernier paragraphe « utile » avant le lien contient titre / entreprise / lieu.
        before = block[:match.start()]
        card: list[str] = []
        for paragraph in reversed(re.split(r"\n\s*\n", before)):
            lines = [ln.strip() for ln in paragraph.splitlines() if ln.strip() and not _NOISE.search(ln.strip())]
            if len(lines) >= 2:
                card = lines
                break
        if not card:
            continue
        offers.append(JobOffer(
            url=f"https://www.linkedin.com/jobs/view/{job_id.group(1)}/",
            source="linkedin_alertes",
            title=card[0],
            company=card[1],
            location=card[2] if len(card) > 2 else "",
            posted_at=received,
            flags=[FLAG],
        ))
    return offers


def _plain_text(raw: bytes) -> tuple[str, str]:
    msg = email.message_from_bytes(raw, policy=policy.default)
    try:
        received = parsedate_to_datetime(msg["Date"]).date().isoformat()
    except (TypeError, ValueError):
        received = ""
    part = msg.get_body(preferencelist=("plain",))
    return (part.get_content() if part else ""), received


class LinkedInEmailScraper(Scraper):
    name = "linkedin_alertes"

    def __init__(self, config: dict[str, Any], *, headless: bool = True,
                 imap_factory: Callable[[], Any] | None = None):
        super().__init__(config, headless=headless)
        self.imap_factory = imap_factory or (lambda: imaplib.IMAP4_SSL(self.config.get("host", "imap.gmail.com")))

    def search(self, queries: list[str], locations: list[str], max_results: int,
               is_known: IsKnown) -> Iterator[JobOffer]:
        address = os.environ.get("GMAIL_ADDRESS", "").strip()
        password = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()
        if not address or not password:
            raise ConfigError(f"Identifiants Gmail absents. {HELP}")
        days = int(self.config.get("days", 14))
        query = f"from:({' OR '.join(SENDERS)}) newer_than:{days}d"
        imap = self.imap_factory()
        try:
            imap.login(address, password)
            imap.select("INBOX", readonly=True)
            _, data = imap.search(None, "X-GM-RAW", f'"{query}"')
            numbers = (data[0] or b"").split()
            log.info("[%s] %d e-mails d'alerte", self.name, len(numbers))
            produced, seen = 0, set()
            for num in reversed(numbers):                      # du plus récent au plus ancien
                _, parts = imap.fetch(num.decode() if isinstance(num, bytes) else num, "(BODY.PEEK[])")
                raw = next((p[1] for p in parts if isinstance(p, tuple)), b"")
                text, received = _plain_text(raw)
                for offer in parse_alert_email(text, received):
                    key = canonical_key(offer.url)
                    if key in seen or is_known(offer.url):
                        continue
                    seen.add(key)
                    produced += 1
                    yield offer
                    if produced >= max_results:
                        return
        finally:
            try:
                imap.logout()
            except Exception:
                pass

    def fetch_one(self, url: str) -> JobOffer | None:
        return None
