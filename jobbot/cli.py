"""Ligne de commande : `python -m jobbot <commande>`.

    search     étape 1 : cherche (alternance + stage), filtre strictement et mémorise les offres
    generate   étape 2 : crée le dossier CV + lettre de chaque offre retenue
    apply      étapes 3 + 4 : validation humaine des PDF, puis dépôt automatique
    run        enchaîne search -> generate -> apply
    add        ajoute une offre à la main à partir de son URL
    status     liste les offres mémorisées
    models     liste les modèles LLM disponibles chez ton fournisseur
    login      se connecte une fois à LinkedIn (session mémorisée)
"""

from __future__ import annotations

import argparse
import logging
import sys

from .llm import LLMError
from .pipeline import add_offer_from_url, make_llm, run_apply, run_generate, run_search
from .profile import load_profile
from .settings import ConfigError, get_settings
from .storage import STATUSES, OfferStore
from .submission.browser import persistent_context
from .submission.linkedin_auth import interactive_login


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobbot", description="Agent de recherche d'alternance / de stage et de candidature.")
    parser.add_argument("-v", "--verbose", action="store_true", help="affiche les détails techniques")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_search_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--sources", help="liste séparée par des virgules (ex. wttj,hellowork,linkedin)")
        p.add_argument("--max", type=int, dest="max_results", help="offres nouvelles max par source")
        p.add_argument("--no-ai", action="store_true", help="n'utilise pas le LLM (règles de filtrage seules)")
        p.add_argument("--track", choices=["alternance", "stage"], action="append",
                       help="ne cherche que cette piste (répétable ; par défaut : toutes les pistes actives)")

    p = sub.add_parser("search", help="étape 1 : recherche + filtrage")
    add_search_args(p)
    p.add_argument("--dry-run", action="store_true", help="affiche le résultat sans rien mémoriser")
    p.add_argument("--recheck", action="store_true", help="réexamine aussi les offres déjà vues (après un changement de règles)")

    p = sub.add_parser("generate", help="étape 2 : génération des CV et lettres")
    p.add_argument("--limit", type=int, help="nombre maximal d'offres à traiter")
    p.add_argument("--no-ai", action="store_true", help="CV maître inchangé + lettre modèle (sans LLM)")

    p = sub.add_parser("apply", help="étapes 3 + 4 : validation puis dépôt")
    p.add_argument("--folder", action="append", help="dossier précis (chemin, nom ou préfixe comme 03) ; répétable")
    p.add_argument("--limit", type=int, help="nombre maximal de candidatures à traiter")
    p.add_argument("--no-submit", action="store_true", help="remplit le formulaire mais N'ENVOIE PAS (pour tester)")
    p.add_argument("--no-ai", action="store_true", help="remplissage des formulaires par règles seulement")

    p = sub.add_parser("run", help="search -> generate -> apply")
    add_search_args(p)
    p.add_argument("--limit", type=int, help="nombre maximal de candidatures à générer et traiter")
    p.add_argument("--no-submit", action="store_true", help="remplit les formulaires sans envoyer")

    p = sub.add_parser("add", help="ajoute une offre à partir de son URL")
    p.add_argument("url")
    p.add_argument("--force", action="store_true", help="ignore le verdict des filtres")
    p.add_argument("--kind", choices=["alternance", "stage"], help="force la piste (sinon : essaie toutes les pistes)")
    p.add_argument("--no-ai", action="store_true")

    p = sub.add_parser("status", help="liste les offres mémorisées")
    p.add_argument("--status", choices=STATUSES, help="filtre sur un statut")

    sub.add_parser("models", help="liste les modèles LLM disponibles")

    p = sub.add_parser("login", help="connexion manuelle unique")
    p.add_argument("site", choices=["linkedin"])
    return parser


def _print_search_report(report) -> None:
    print("\n" + "=" * 60)
    print(f"Offres lues : {report.scanned} | retenues : {len(report.kept)} | rejetées : {report.rejected}")
    for kind, scanned in sorted(report.scanned_by_kind.items()):
        print(f"  {kind:<10} lues : {scanned:>3} | retenues : {report.kept_by_kind.get(kind, 0)}")
    if report.reasons:
        print("Raisons de rejet :")
        for reason, count in report.reasons.most_common():
            print(f"  {count:>3} x {reason}")
    for error in report.errors:
        print(f"! {error}")
    if report.kept:
        print("\nÉtape suivante : python -m jobbot generate")


def main(argv: list[str] | None = None) -> int:
    # Console Windows : évite les erreurs d'encodage sur les accents.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:
            pass

    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    settings = get_settings()
    settings.ensure_dirs()
    store = OfferStore(settings.db_path)
    try:
        return _dispatch(args, settings, store)
    except (ConfigError, LLMError, FileNotFoundError) as exc:
        print(f"\nErreur : {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrompu.")
        return 130
    finally:
        store.close()


def _dispatch(args: argparse.Namespace, settings, store: OfferStore) -> int:
    command = args.command
    if command == "search":
        sources = args.sources.split(",") if args.sources else None
        report = run_search(settings, store, sources=sources, max_per_source=args.max_results,
                            use_ai=not args.no_ai, dry_run=args.dry_run, recheck=args.recheck, tracks=args.track)
        _print_search_report(report)
    elif command == "generate":
        run_generate(settings, store, load_profile(settings), limit=args.limit, use_ai=not args.no_ai)
    elif command == "apply":
        run_apply(settings, store, load_profile(settings), folders=args.folder, limit=args.limit,
                  submit=not args.no_submit, use_ai=not args.no_ai)
    elif command == "run":
        profile = load_profile(settings)
        sources = args.sources.split(",") if args.sources else None
        report = run_search(settings, store, sources=sources, max_per_source=args.max_results,
                            use_ai=not args.no_ai, tracks=args.track)
        _print_search_report(report)
        bundles = run_generate(settings, store, profile, limit=args.limit, use_ai=not args.no_ai)
        if bundles:
            run_apply(settings, store, profile, limit=args.limit, submit=not args.no_submit, use_ai=not args.no_ai)
    elif command == "add":
        add_offer_from_url(settings, store, args.url, force=args.force, use_ai=not args.no_ai, kind=args.kind)
    elif command == "status":
        items = store.list(args.status) if args.status else store.list()
        if not items:
            print("Aucune offre mémorisée.")
        for item in items:
            print(f"[{item.status:<9}] {item.offer.kind[:5]:<5} | {item.offer.title[:46]:<46} | "
                  f"{item.offer.company[:22]:<22} | {item.reason[:64]}")
        print("\nTotaux :", ", ".join(f"{k}={v}" for k, v in sorted(store.counts().items())) or "aucun")
    elif command == "models":
        llm = make_llm(settings, required=True)
        available = llm.list_models()
        print(f"Modèles disponibles chez {settings.llm_base_url} :")
        for model in available:
            marks = " (principal)" if model == llm.models[0] else " (secours)" if model in llm.models else ""
            print(f"  {model}{marks}")
        missing = [m for m in llm.models if m not in available]
        if missing:
            print("\n! Configurés mais introuvables : " + ", ".join(missing) + " -> corrige LLM_MODEL / LLM_FALLBACK_MODELS dans .env")
    elif command == "login":
        with persistent_context(settings, headless=False) as context:
            interactive_login(context)
        print("Session LinkedIn enregistrée.")
    return 0
