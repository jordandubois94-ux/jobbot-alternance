"""Dossier d'une offre : lettre de motivation + récapitulatif.

Contenu de `outputs/AAAA-MM-JJ/NN_entreprise_poste/` :

    Lettre_Motivation_Dubois_Jordan.pdf   lettre 1 page A4, à joindre
    Lettre_Motivation_Dubois_Jordan.txt   même lettre en texte, à coller dans un formulaire
    infos_offre.txt                       récapitulatif lisible (URL, début, points d'attention…)
    offre.json                            offre complète (relue par la page récap)
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..llm import LLMClient
from ..models import JobOffer
from ..profile import Profile
from ..settings import Settings
from ..textutils import clean_job_title, slugify, truncate
from . import cover_letter
from .pdf import PdfRenderer

log = logging.getLogger("jobbot.bundle")


@dataclass
class Bundle:
    folder: Path
    letter_pdf: Path
    letter_txt: Path
    offer: JobOffer

    @property
    def letter_text(self) -> str:
        return self.letter_txt.read_text(encoding="utf-8") if self.letter_txt.exists() else ""


def day_dir(outputs_dir: Path, today: date) -> Path:
    """Dossier du jour : outputs/2026-12-10/."""
    return outputs_dir / today.isoformat()


def next_folder(parent: Path, offer: JobOffer) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    numbers = [int(m.group(1)) for p in parent.iterdir()
               if p.is_dir() and (m := re.match(r"(\d+)_", p.name))]
    number = max(numbers, default=0) + 1
    name = f"{number:02d}_{slugify(offer.company, 20) or 'entreprise'}_{slugify(clean_job_title(offer.title), 30) or 'offre'}"
    return parent / name


def info_text(offer: JobOffer, flags: list[str], today: date) -> str:
    lines = [
        f"TYPE : {offer.kind.upper()}",
        f"OFFRE : {offer.title}",
        f"ENTREPRISE : {offer.company}",
        f"LIEU : {offer.location or 'non précisé'}",
        f"CONTRAT : {offer.contract or 'non précisé'}",
        f"SOURCE : {offer.source}",
        f"PUBLIÉE : {offer.posted_at or 'non précisé'}",
        (f"DURÉE DÉTECTÉE : {offer.duration or 'non précisée'}" if offer.kind == "stage"
         else f"RYTHME DÉTECTÉ : {offer.rhythm or 'non précisé'}"),
        f"DÉBUT DÉTECTÉ : {offer.start_date or 'non précisé'}",
        f"URL : {offer.url}",
    ]
    if offer.apply_url and offer.apply_url != offer.url:
        lines.append(f"URL DE CANDIDATURE : {offer.apply_url}")
    lines.append(f"PRÉPARÉ LE : {today.strftime('%d/%m/%Y')}")
    if flags:
        lines += ["", "POINTS D'ATTENTION (à vérifier avant d'envoyer) :"] + [f"  - {f}" for f in flags]
    lines += ["", "--- EXTRAIT DE L'ANNONCE ---", truncate(offer.description, 1800)]
    return "\n".join(lines) + "\n"


def generate_bundle(offer: JobOffer, *, llm: LLMClient | None, settings: Settings, profile: Profile,
                    master_md: str, renderer: PdfRenderer, today: date | None = None) -> Bundle:
    """Écrit la lettre (PDF + txt) et le récapitulatif dans le dossier du jour.

    Lève DocumentError si la lettre ne tient pas sur une page A4. En cas d'erreur, le dossier est supprimé.
    """
    today = today or date.today()
    profile = profile.for_kind(offer.kind)      # stage : objectif et contrat du stage
    folder = next_folder(day_dir(settings.outputs_dir, today), offer)
    folder.mkdir(parents=True)
    try:
        paragraphs, letter_flags = cover_letter.write_letter(llm, offer, master_md, profile,
                                                             settings.letter_template_path)
        letter_pdf = folder / f"Lettre_Motivation_{profile.file_suffix}.pdf"
        letter_html = cover_letter.render_letter_html(offer, profile, paragraphs, today)
        renderer.render(letter_html, letter_pdf, fs_range=(9.5, 12.0), fill_page=False)
        letter_txt = letter_pdf.with_suffix(".txt")
        letter_txt.write_text(cover_letter.letter_plain_text(paragraphs, profile), encoding="utf-8")

        flags = list(dict.fromkeys(offer.flags + letter_flags))
        (folder / "infos_offre.txt").write_text(info_text(offer, flags, today), encoding="utf-8")
        offer.flags = flags
        (folder / "offre.json").write_text(json.dumps(offer.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        _remove_folder(folder)              # pas de dossier à moitié écrit
        raise
    log.info("Dossier %s prêt", folder.name)
    return Bundle(folder, letter_pdf, letter_txt, offer)


def _remove_folder(folder: Path) -> None:
    for child in folder.iterdir():
        child.unlink()
    folder.rmdir()


def load_bundle(folder: Path) -> Bundle:
    """Recharge un dossier préparé par `generate_bundle`."""
    folder = Path(folder)
    offer_json = folder / "offre.json"
    if not offer_json.exists():
        raise FileNotFoundError(f"Dossier d'offre introuvable ou incomplet : {folder}")
    offer = JobOffer.from_dict(json.loads(offer_json.read_text(encoding="utf-8")))
    letters = sorted(folder.glob("Lettre_Motivation_*.pdf"))
    letter_pdf = letters[0] if letters else folder / "Lettre_Motivation.pdf"
    return Bundle(folder, letter_pdf, letter_pdf.with_suffix(".txt"), offer)
