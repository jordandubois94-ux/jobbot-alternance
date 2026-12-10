"""Pistes de recherche : « alternance » (par défaut) et « stage ».

Une piste = des requêtes, des URL de recherche par site et des règles de filtrage.
Dans `config/search.yaml` :

    queries / sites / filters      -> piste ALTERNANCE (format historique, inchangé)
    stage:                         -> piste STAGE
      enabled: true
      queries: [...]               requêtes propres au stage
      sites: {wttj: {...}}         surcharge site par site (ex. filtre « stage » dans l'URL)
      filters: {...}               available_from / available_until / max_duration_months
                                   (les réglages communs : require_idf, strict_web, extra_* sont hérités)

Les lieux et `max_results_per_source` sont hérités de la configuration générale si la
piste stage ne les redéfinit pas.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .filtering import FilterConfig
from .settings import ConfigError

KIND_LABELS = {"alternance": "Alternance", "stage": "Stage"}


@dataclass(frozen=True)
class Track:
    kind: str
    queries: list[str]
    locations: list[str]
    sites: dict[str, Any]
    filters: FilterConfig
    max_results: int

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)

    def scraper_config(self) -> dict[str, Any]:
        """Configuration à passer à `build_scrapers` (seule la clé `sites` y est lue)."""
        return {"sites": self.sites}


def _merge_sites(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = {name: dict(cfg or {}) for name, cfg in (base or {}).items()}
    for name, cfg in (override or {}).items():
        merged[name] = {**merged.get(name, {}), **(cfg or {})}
    return merged


def load_tracks(config: dict[str, Any], only: list[str] | None = None) -> list[Track]:
    """Pistes actives, dans l'ordre alternance -> stage. `only` restreint (ex. ["stage"])."""
    if only:
        unknown = [k for k in only if k not in KIND_LABELS]
        if unknown:
            raise ConfigError(f"Piste inconnue : {', '.join(unknown)} (disponibles : {', '.join(KIND_LABELS)})")

    locations = list(config.get("locations") or [])
    limit = int(config.get("max_results_per_source", 40))
    base_filters = config.get("filters") or {}
    tracks: list[Track] = []

    if config.get("alternance_enabled", True):
        tracks.append(Track(
            kind="alternance",
            queries=list(config.get("queries") or []),
            locations=locations,
            sites=_merge_sites(config.get("sites") or {}, {}),
            filters=FilterConfig.from_dict(base_filters, kind="alternance"),
            max_results=limit,
        ))

    stage = config.get("stage") or {}
    if stage.get("enabled", False):
        tracks.append(Track(
            kind="stage",
            queries=list(stage.get("queries") or []),
            locations=list(stage.get("locations") or locations),
            sites=_merge_sites(config.get("sites") or {}, stage.get("sites") or {}),
            filters=FilterConfig.from_dict({**base_filters, **(stage.get("filters") or {})}, kind="stage"),
            max_results=int(stage.get("max_results_per_source", limit)),
        ))

    if only:
        tracks = [t for t in tracks if t.kind in only]
        missing = [k for k in only if k not in {t.kind for t in tracks}]
        if missing:
            raise ConfigError(f"Piste désactivée dans config/search.yaml : {', '.join(missing)} "
                              "(mets `enabled: true` dans la section correspondante)")
    return tracks
