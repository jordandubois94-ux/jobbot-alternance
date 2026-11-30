"""Orchestration des 4 étapes : recherche -> génération -> validation -> dépôt.

Chaque fonction est indépendante : tu peux lancer une étape seule (`search`, `generate`, `apply`)
ou tout enchaîner (`run`).
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .documents.bundle import Bundle, generate_bundle, load_bundle
from .documents.pdf import DocumentError, PdfRenderer
from .filtering import FilterConfig, evaluate
from .filtering.ai_review import review_offer
from .llm import LLMClient, LLMError
from .models import JobOffer
from .profile import Profile
from .scraping import build_scrapers, scraper_for_url
from .documents.cv_source import load_cv_master
from .settings import Settings, load_search_config
from .storage import OfferStore, StoredOffer
from .submission import review
from .submission.applier import Outcome, apply_to_offer
from .submission.browser import persistent_context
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


def decide(offer: JobOffer, cfg: FilterConfig, store: OfferStore, llm: LLMClient | None) -> tuple[str, str]:
    """Verdict complet d'une offre -> (statut, raison). Met aussi à jour offer.kind / flags / rhythm / dates."""
    offer.kind = cfg.kind
    verdict = evaluate(offer, cfg)
    offer.rhythm, offer.start_date, offer.duration = verdict.rhythm, verdict.start_date, verdict.duration
    if not verdict.accepted:
        return "rejected", verdict.reason
    offer.flags = list(dict.fromkeys(offer.flags + verdict.flags))
    if store.is_duplicate(offer):
        return "rejected", "doublon (même offre déjà vue sur une autre source)"
    if llm is not None:
        ai = review_offer(llm, offer, cfg)
        if ai.veto:
            return "rejected", ai.reason
        if not ai.checked:
            offer.flags.append("non contre-vérifiée par l'IA")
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
               max_per_source: int | None = None, use_ai: bool = True, dry_run: bool = False,
               recheck: bool = False, tracks: list[str] | None = None, say: Say = print) -> SearchReport:
    """Étape 1 pour chaque piste active (alternance, stage) : scraping -> filtres -> mémoire."""
    config = load_search_config(settings)
    names = sources or config.get("sources") or ["wttj", "hellowork", "linkedin"]
    llm = make_llm(settings) if (use_ai and not dry_run) else None
    if use_ai and not dry_run and llm is None:
        say("! LLM_API_KEY absente : contre-vérification IA désactivée (règles seules).")

    report = SearchReport()
    for track in load_tracks(config, tracks):
        say(f"\n=============== Piste : {track.label} ===============")
        _search_track(settings, store, track, names, max_per_source or track.max_results,
                      llm=llm, dry_run=dry_run, recheck=recheck, report=report, say=say)
    return report


def _search_track(settings: Settings, store: OfferStore, track: Track, names: list[str], limit: int, *,
                  llm: LLMClient | None, dry_run: bool, recheck: bool, report: SearchReport, say: Say) -> None:
    if recheck:
        known: Callable[[str], bool] = lambda url: False
    else:
        known = lambda url: store.is_known(canonical_key(url), track.kind)
    for scraper in build_scrapers(names, track.scraper_config(), headless=settings.scrape_headless):
        say(f"\n--- {scraper.name} ({track.label.lower()}) ---")
        found = 0
        try:
            for offer in scraper.search(track.queries, track.locations, limit, known):
                found += 1
                report.scanned += 1
                report.scanned_by_kind[track.kind] += 1
                status, reason = decide(offer, track.filters, store, llm)
                if status == "rejected":
                    report.reasons[_reason_bucket(reason)] += 1
                    say(f"  x {offer.title[:55]:<55} | {offer.company[:22]:<22} -> {reason}")
                else:
                    report.kept.append(offer)
                    say(f"  OK {offer.title[:54]:<54} | {offer.company[:22]:<22} {('(' + reason + ')') if reason else ''}")
                if not dry_run:
                    store.save(offer, status, reason)
        except Exception as exc:
            log.exception("Source %s en erreur", scraper.name)
            report.errors.append(f"{scraper.name} ({track.kind}) : {exc}")
            say(f"  ! {scraper.name} a rencontré une erreur : {exc}")
        if found == 0:
            say("  (aucune nouvelle offre : tout est déjà connu, ou le site n'a rien renvoyé / était injoignable ;"
                "\n   relance avec « python -m jobbot -v search » pour voir les détails)")


def add_offer_from_url(settings: Settings, store: OfferStore, url: str, *, force: bool = False,
                       use_ai: bool = True, kind: str | None = None, say: Say = print) -> JobOffer | None:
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
    llm = make_llm(settings) if use_ai else None
    status, reason, rejections = "rejected", "", []
    for track in tracks:
        status, reason = decide(offer, track.filters, store, llm)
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
    say(f"Offre ajoutée comme {offer.kind} (statut : retenue). Lance `python -m jobbot generate` pour créer le CV et la lettre.")
    return offer


# --------------------------------------------------------------------------
# Étape 2 : génération des documents
# --------------------------------------------------------------------------
def run_generate(settings: Settings, store: OfferStore, profile: Profile, *, limit: int | None = None,
                 use_ai: bool = True, say: Say = print) -> list[Bundle]:
    pending = store.list("kept")
    if limit:
        pending = pending[:limit]
    if not pending:
        say("Aucune offre retenue en attente de génération.")
        return []
    # CV maître construit depuis profile.yaml (titre et accroche propres à chaque piste)
    masters = {kind: load_cv_master(settings, profile, kind) for kind in ("alternance", "stage")}
    llm = make_llm(settings) if use_ai else None
    if use_ai and llm is None:
        say("! LLM_API_KEY absente : accroche du CV maître conservée et lettre = modèle config/lettre_modele.txt.")
    settings.ensure_dirs()
    bundles: list[Bundle] = []
    with PdfRenderer() as renderer:
        for item in pending:
            offer = item.offer
            say(f"\nGénération : {offer.title} | {offer.company}")
            try:
                bundle = generate_bundle(offer, llm=llm, settings=settings, profile=profile,
                                         master_md=masters[offer.kind], renderer=renderer)
            except (DocumentError, OSError, ValueError) as exc:
                say(f"  ! échec : {exc}")
                store.update(offer.key, status="failed", reason=f"génération : {exc}")
                continue
            store.update(offer.key, status="generated", folder=str(bundle.folder))
            bundles.append(bundle)
            say(f"  -> {bundle.folder}")
    return bundles


# --------------------------------------------------------------------------
# Étapes 3 + 4 : validation humaine puis dépôt
# --------------------------------------------------------------------------
def run_apply(settings: Settings, store: OfferStore, profile: Profile, *, folders: list[str] | None = None,
              limit: int | None = None, submit: bool = True, use_ai: bool = True, say: Say = print) -> None:
    queue: list[tuple[Bundle, StoredOffer | None]] = []
    if folders:
        for folder in folders:
            bundle = load_bundle(resolve_folder(settings, folder))
            queue.append((bundle, store.get(bundle.offer.key)))
    else:
        items = store.list("generated")
        if limit:
            items = items[:limit]
        for item in items:
            try:
                queue.append((load_bundle(Path(item.folder)), item))
            except FileNotFoundError as exc:
                say(f"! dossier ignoré ({exc})")
    if not queue:
        say("Aucun dossier prêt à envoyer. Lance d'abord `python -m jobbot generate`.")
        return

    masters = {kind: load_cv_master(settings, profile, kind) for kind in ("alternance", "stage")}
    llm = make_llm(settings) if use_ai else None
    if llm is None:
        say("! LLM_API_KEY absente : remplissage des formulaires par règles seulement (sans IA).")

    with persistent_context(settings, headless=False) as context:
        for bundle, _ in queue:
            offer = bundle.offer
            decision = review.review_documents(context, bundle)
            if decision == review.QUIT:
                say("Arrêt demandé.")
                break
            if decision == review.NO:
                _set(store, offer, "skipped", "refusée à la validation")
                say("Offre passée.")
                continue
            result = apply_to_offer(context, bundle, llm=llm, profile=profile, settings=settings,
                                    master_md=masters[offer.kind], submit=submit)
            say(f"\nRésultat : {result.outcome.value} — {result.note}")
            status = {Outcome.SENT: "applied", Outcome.SKIPPED: "skipped", Outcome.FAILED: "failed",
                      Outcome.FILLED: "generated"}[result.outcome]
            _set(store, offer, status, result.note, folder=str(bundle.folder))


def resolve_folder(settings: Settings, arg: str) -> Path:
    """Chemin complet, nom de dossier, ou simple préfixe (ex. « 03 ») dans outputs/candidatures."""
    direct = Path(arg)
    if direct.is_dir():
        return direct
    candidates = sorted(p for p in settings.outputs_dir.glob(f"{arg}*") if p.is_dir())
    if not candidates:
        raise FileNotFoundError(f"Aucun dossier de candidature ne correspond à « {arg} » dans {settings.outputs_dir}")
    return candidates[0]


def _set(store: OfferStore, offer: JobOffer, status: str, reason: str, folder: str = "") -> None:
    if store.get(offer.key) is None:      # ancien dossier jamais enregistré : on l'ajoute
        store.save(offer, status, reason, folder)
    else:
        store.update(offer.key, status=status, reason=reason, folder=folder or None)
