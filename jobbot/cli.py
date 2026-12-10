"""Ligne de commande : `python -m jobbot [commande]`.

    (rien) / run   cherche les nouvelles offres, écrit leurs lettres, ouvre la page récap du jour
    search         cherche (alternance + stage), filtre et mémorise les nouvelles offres
    letters        écrit la lettre de chaque offre retenue
    add            ajoute une offre à la main à partir de son URL
    envoyee        marque une offre comme envoyée (ex. `envoyee 03`)
    status         liste les offres mémorisées
    models         liste les modèles LLM disponibles chez ton fournisseur
"""

from __future__ import annotations

import argparse
import glob
import logging
import sys
import webbrowser
from datetime import date
from pathlib import Path

from .documents.bundle import day_dir
from .documents.recap import recap_for_day
from .llm import LLMError
from .pipeline import add_offer_from_url, make_llm, run_letters, run_search
from .profile import load_profile
from .settings import ConfigError, Settings, get_settings
from .storage import STATUSES, OfferStore


def _today() -> date:
    return date.today()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jobbot", description="Offres du jour + lettres de motivation.")
    parser.add_argument("-v", "--verbose", action="store_true", help="affiche les détails techniques")
    sub = parser.add_subparsers(dest="command")

    def add_search_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--sources", help="liste séparée par des virgules (ex. francetravail,labonnealternance,linkedin_alertes,hellowork)")
        p.add_argument("--max", type=int, dest="max_results", help="offres nouvelles max par source")
        p.add_argument("--track", choices=["alternance", "stage"], action="append",
                       help="ne cherche que cette piste (répétable ; par défaut : toutes les pistes actives)")

    p = sub.add_parser("run", help="search -> letters -> page récap (commande par défaut)")
    add_search_args(p)
    p.add_argument("--limit", type=int, help="nombre maximal de lettres à écrire")
    p.add_argument("--no-ai", action="store_true", help="lettre modèle, sans LLM")
    p.add_argument("--no-open", action="store_true", help="n'ouvre pas la page récap dans le navigateur")

    p = sub.add_parser("search", help="recherche + filtrage")
    add_search_args(p)
    p.add_argument("--dry-run", action="store_true", help="affiche le résultat sans rien mémoriser")
    p.add_argument("--recheck", action="store_true", help="réexamine aussi les offres déjà vues (après un changement de règles)")

    p = sub.add_parser("letters", help="écrit les lettres des offres retenues")
    p.add_argument("--limit", type=int, help="nombre maximal de lettres à écrire")
    p.add_argument("--no-ai", action="store_true", help="lettre modèle, sans LLM")
    p.add_argument("--no-open", action="store_true", help="n'ouvre pas la page récap dans le navigateur")

    p = sub.add_parser("add", help="ajoute une offre à partir de son URL")
    p.add_argument("url")
    p.add_argument("--force", action="store_true", help="ignore le verdict des filtres")
    p.add_argument("--kind", choices=["alternance", "stage"], help="force la piste (sinon : essaie toutes les pistes)")

    p = sub.add_parser("envoyee", help="marque une offre comme envoyée")
    p.add_argument("dossier", help="numéro (ex. 03), nom ou chemin du dossier de l'offre")
    p.add_argument("--jour", help="jour du dossier (AAAA-MM-JJ) ; par défaut : aujourd'hui, puis les jours précédents")

    p = sub.add_parser("status", help="liste les offres mémorisées")
    p.add_argument("--status", choices=STATUSES, help="filtre sur un statut")

    sub.add_parser("models", help="liste les modèles LLM disponibles")
    return parser


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Sans commande (`python -m jobbot` ou `python -m jobbot -v`), lance `run`."""
    argv = list(sys.argv[1:] if argv is None else argv)
    args = _parser().parse_args(argv)
    return _parser().parse_args([*argv, "run"]) if args.command is None else args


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


def main(argv: list[str] | None = None) -> int:
    # Console Windows : évite les erreurs d'encodage sur les accents.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:
            pass

    args = _parse_args(argv)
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


def resolve_folder(settings: Settings, arg: str, today: date) -> Path:
    """Chemin direct, sinon numéro / nom cherché dans le dossier du jour, puis dans les jours précédents."""
    direct = Path(arg)
    if direct.is_dir():
        return direct
    today_dir = day_dir(settings.outputs_dir, today)
    days = [today_dir] + sorted((p for p in settings.outputs_dir.glob("????-??-??")
                                 if p.is_dir() and p != today_dir and p.name < today_dir.name), reverse=True)
    pattern = f"{int(arg):02d}_*" if arg.isdigit() else f"{glob.escape(arg)}*"   # « 3 » = 03_, jamais 30_
    for day in days:
        matches = sorted(p for p in day.glob(pattern) if p.is_dir())
        if matches:
            return matches[0]
    raise FileNotFoundError(f"Aucun dossier d'offre ne correspond à « {arg} » dans {settings.outputs_dir}")


def _show_recap(settings: Settings, store: OfferStore, today: date, open_it: bool) -> None:
    path = recap_for_day(settings, store, today)
    if path is None:
        print("\nAucune offre préparée aujourd'hui.")
        return
    print(f"\nPage récap : {path}")
    if open_it:
        webbrowser.open(path.resolve().as_uri())


def _mark_sent(args: argparse.Namespace, settings: Settings, store: OfferStore) -> int:
    today = date.fromisoformat(args.jour) if args.jour else _today()
    folder = resolve_folder(settings, args.dossier, today)
    matches = [s for s in store.list() if s.folder and Path(s.folder).resolve() == folder.resolve()]
    if not matches:
        raise FileNotFoundError(f"Le dossier {folder} n'est lié à aucune offre mémorisée.")
    stored = matches[0]
    store.update(stored.offer.key, status="sent", reason="envoyée")
    print(f"Envoyée : {stored.offer.title} | {stored.offer.company}")
    recap_for_day(settings, store, date.fromisoformat(folder.parent.name))
    return 0


def _dispatch(args: argparse.Namespace, settings: Settings, store: OfferStore) -> int:
    command = args.command
    if command in ("run", "search"):
        sources = args.sources.split(",") if args.sources else None
        extra = {"dry_run": args.dry_run, "recheck": args.recheck} if command == "search" else {}
        report = run_search(settings, store, sources=sources, max_per_source=args.max_results,
                            tracks=args.track, **extra)
        _print_search_report(report)
        if command == "search":
            if report.kept and not args.dry_run:
                print("\nÉtape suivante : python -m jobbot letters")
            return 0
    if command in ("run", "letters"):
        profile = load_profile(settings)
        today = _today()
        run_letters(settings, store, profile, limit=args.limit, use_ai=not args.no_ai, today=today)
        _show_recap(settings, store, today, open_it=not args.no_open)
    elif command == "add":
        add_offer_from_url(settings, store, args.url, force=args.force, kind=args.kind)
    elif command == "envoyee":
        return _mark_sent(args, settings, store)
    elif command == "status":
        items = store.list(args.status) if args.status else store.list()
        if not items:
            print("Aucune offre mémorisée.")
        for item in items:
            folder = Path(item.folder).name[:2] if item.folder else "  "
            print(f"[{item.status:<8}] {folder} {item.offer.kind[:5]:<5} | {item.offer.title[:46]:<46} | "
                  f"{item.offer.company[:22]:<22} | {item.reason[:60]}")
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
    return 0
