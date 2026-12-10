"""Orchestration : recherche des nouvelles offres -> lettre de motivation pour chacune.

Chaque étape peut se lancer seule (`search`, `letters`) ou tout s'enchaîner (`run`).
L'envoi des candidatures, lui, est fait à la main.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from .documents.bundle import Bundle, generate_bundle
from .documents.pdf import PdfRenderer
from .filtering import FilterConfig, evaluate
from .llm import LLMClient, LLMError
from .models import JobOffer
from .profile import Profile
from .scraping import build_scrapers, scraper_for_url
from .documents.cv_source import load_cv_master
from .settings import ConfigError, Settings, load_search_config
from .storage import OfferStore
from .textutils import canonical_key
from .tracks import Track, load_tracks

log = logging.getLogger("jobbot.pipeline")
Say = Callable[[str], None]


# --------------------------------------------------------------------------
# Utilitaires
# --------------------------------------------------------------------------
def make_llm(settings: Settings, *, required: bool = False) -> LLMClient | None:
    """Crée le client LLM. Si la clé manque : erreur si `required`, sinon None (mode sans IA)."""
    try:
        return LLMClient(settings)
    except LLMError:
        if required:
            raise
        return None


def decide(offer: JobOffer, cfg: FilterConfig, store: OfferStore) -> tuple[str, str]:
    """Verdict complet d'une offre -> (statut, raison). Met aussi à jour offer.kind / flags / rhythm / dates."""
    offer.kind = cfg.kind
    verdict = evaluate(offer, cfg)
    offer.rhythm, offer.start_date, offer.duration = verdict.rhythm, verdict.start_date, verdict.duration
    if not verdict.accepted:
        return "rejected", verdict.reason
    offer.flags = list(dict.fromkeys(offer.flags + verdict.flags))
    if store.is_duplicate(offer):
        return "rejected", "doublon (même offre déjà vue sur une autre source)"
    return "kept", "; ".join(offer.flags)


# --------------------------------------------------------------------------
# Étape 1 : recherche et filtrage
# --------------------------------------------------------------------------
@dataclass
class SearchReport:
    scanned: int = 0
    kept: list[JobOffer] = field(default_factory=list)
    reasons: Counter = field(default_factory=Counter)
    errors: list[str] = field(default_factory=list)
    scanned_by_kind: Counter = field(default_factory=Counter)

    @property
    def kept_by_kind(self) -> Counter:
        return Counter(o.kind for o in self.kept)

    @property
    def rejected(self) -> int:
        return sum(self.reasons.values())


def _reason_bucket(reason: str) -> str:
    return reason.split("(")[0].strip()


def run_search(settings: Settings, store: OfferStore, *, sources: list[str] | None = None,
               max_per_source: int | None = None, dry_run: bool = False,
               recheck: bool = False, tracks: list[str] | None = None, say: Say = print) -> SearchReport:
    """Étape 1 pour chaque piste active (alternance, stage) : scraping -> filtres -> mémoire."""
    config = load_search_config(settings)
    names = sources or config.get("sources") or ["francetravail", "labonnealternance", "linkedin_alertes", "hellowork"]
    report = SearchReport()
    for track in load_tracks(config, tracks):
        say(f"\n=============== Piste : {track.label} ===============")
        _search_track(settings, store, track, names, max_per_source or track.max_results,
                      dry_run=dry_run, recheck=recheck, report=report, say=say)
    return report


def _search_track(settings: Settings, store: OfferStore, track: Track, names: list[str], limit: int, *,
                  dry_run: bool, recheck: bool, report: SearchReport, say: Say) -> None:
    if recheck:
        known: Callable[[str], bool] = lambda url: False
    else:
        known = lambda url: store.is_known(canonical_key(url), track.kind)
    for scraper in build_scrapers(names, track.scraper_config(), headless=settings.scrape_headless):
        if hasattr(scraper, "supports") and not scraper.supports(track.kind):     # ex. les API d'alternance pour la piste stage
            continue
        say(f"\n--- {scraper.name} ({track.label.lower()}) ---")
        found = 0
        try:
            for offer in scraper.search(track.queries, track.locations, limit, known):
                found += 1
                report.scanned += 1
                report.scanned_by_kind[track.kind] += 1
                status, reason = decide(offer, track.filters, store)
                if status == "rejected":
                    report.reasons[_reason_bucket(reason)] += 1
                    say(f"  x {offer.title[:55]:<55} | {offer.company[:22]:<22} -> {reason}")
                else:
                    report.kept.append(offer)
                    say(f"  OK {offer.title[:54]:<54} | {offer.company[:22]:<22} {('(' + reason + ')') if reason else ''}")
                if not dry_run:
                    store.save(offer, status, reason)
        except ConfigError as exc:              # clé d'API absente : la source est simplement ignorée
            say(f"  - source ignorée : {exc}")
            continue
        except Exception as exc:
            log.exception("Source %s en erreur", scraper.name)
            report.errors.append(f"{scraper.name} ({track.kind}) : {exc}")
            say(f"  ! {scraper.name} a rencontré une erreur : {exc}")
        if found == 0:
            say("  (aucune nouvelle offre : tout est déjà connu, ou le site n'a rien renvoyé / était injoignable ;"
                "\n   relance avec « python -m jobbot -v search » pour voir les détails)")


def add_offer_from_url(settings: Settings, store: OfferStore, url: str, *, force: bool = False,
                       kind: str | None = None, say: Say = print) -> JobOffer | None:
    """Ajoute à la main une offre (par son URL) et lui applique les mêmes filtres.

    Sans `kind`, l'offre est essayée sur chaque piste active (alternance puis stage) :
    la première qui l'accepte l'emporte.
    """
    config = load_search_config(settings)
    tracks = load_tracks(config, [kind] if kind else None)
    scraper = scraper_for_url(url, config, headless=settings.scrape_headless)
    offer = scraper.fetch_one(url)
    if offer is None or not offer.title:
        say("Impossible de lire cette offre (page protégée ou structure inconnue).")
        return None
    say(f"Offre lue : {offer.title} | {offer.company} | {offer.location}")
    status, reason, rejections = "rejected", "", []
    for track in tracks:
        status, reason = decide(offer, track.filters, store)
        if status == "kept":
            break
        rejections.append(f"{track.label.lower()} : {reason}")
    if status == "rejected":
        offer.kind = tracks[0].kind if tracks else offer.kind
        reason = " | ".join(rejections)
    if status == "rejected" and not force:
        say(f"Offre REJETÉE : {reason}\n(utilise --force pour l'ajouter quand même)")
        store.save(offer, "rejected", reason)
        return None
    if status == "rejected":
        offer.flags.append(f"ajoutée avec --force malgré : {reason}")
        reason = "ajout manuel forcé"
    store.save(offer, "kept", reason)
    say(f"Offre ajoutée comme {offer.kind} (statut : retenue). Lance `python -m jobbot letters` pour écrire sa lettre.")
    return offer


# --------------------------------------------------------------------------
# Étape 2 : lettres de motivation
# --------------------------------------------------------------------------
def run_letters(settings: Settings, store: OfferStore, profile: Profile, *, limit: int | None = None,
                use_ai: bool = True, today: date | None = None, say: Say = print) -> list[Bundle]:
    """Écrit la lettre de chaque offre retenue (ou en échec la fois précédente).

    Une lettre en échec n'arrête pas les autres : l'offre passe `failed` et sera retentée au prochain lancement.
    """
    pending = store.list("kept", "failed")      # une lettre en échec est retentée au lancement suivant
    if limit:
        pending = pending[:limit]
    if not pending:
        say("Aucune nouvelle offre en attente de lettre.")
        return []
    # Source de faits de la lettre : le CV reconstruit depuis profile.yaml (propre à chaque piste)
    masters = {kind: load_cv_master(settings, profile, kind) for kind in ("alternance", "stage")}
    llm = make_llm(settings) if use_ai else None
    if use_ai and llm is None:
        say("! LLM_API_KEY absente : lettre = modèle config/lettre_modele*.txt.")
    bundles: list[Bundle] = []
    with PdfRenderer() as renderer:
        for item in pending:
            offer = item.offer
            say(f"\nLettre : {offer.title} | {offer.company}")
            try:
                bundle = generate_bundle(offer, llm=llm, settings=settings, profile=profile,
                                         master_md=masters[offer.kind], renderer=renderer, today=today)
            except Exception as exc:                # jamais d'arrêt global : on passe à l'offre suivante
                log.exception("Lettre impossible pour %s", offer.url)
                say(f"  ! échec : {exc}")
                store.update(offer.key, status="failed", reason=f"lettre : {exc}")
                continue
            store.update(offer.key, status="ready", reason="; ".join(bundle.offer.flags), folder=str(bundle.folder))
            bundles.append(bundle)
            say(f"  -> {bundle.folder}")
    return bundles
