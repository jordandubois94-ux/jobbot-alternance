"""Modèle de données d'une offre d'emploi."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

from .textutils import canonical_key, norm


@dataclass
class JobOffer:
    url: str
    source: str = "manuel"
    title: str = ""
    company: str = ""
    location: str = ""
    contract: str = ""          # type de contrat tel qu'annoncé par la source
    description: str = ""
    posted_at: str = ""
    apply_url: str = ""         # URL externe de candidature, si connue
    kind: str = "alternance"    # piste de recherche : "alternance" ou "stage" (voir jobbot/tracks.py)
    # Renseignés par le filtrage
    rhythm: str = ""
    start_date: str = ""
    duration: str = ""          # stage : durée annoncée
    flags: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return canonical_key(self.url)

    @property
    def fingerprint(self) -> str:
        """Même entreprise + même intitulé = même offre, même publiée sur 2 sites."""
        return f"{norm(self.company)}|{norm(self.title)}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JobOffer":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})
