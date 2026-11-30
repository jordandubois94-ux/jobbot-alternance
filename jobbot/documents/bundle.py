"""Dossier de candidature d'une offre : CV + lettre + récapitulatif.

Contenu de `outputs/candidatures/NN_Entreprise_Poste/` :

    CV_Dubois_Jordan.pdf                  CV 1 page A4 (accroche adaptée, reste du CV maître intact)
    Lettre_Motivation_Dubois_Jordan.pdf   lettre 1 page A4 (3 paragraphes)
    infos_offre.txt                       récapitulatif lisible (URL, rythme, points d'attention…)
    offre.json                            offre complète, utilisée par l'étape de dépôt
    Lettre_Motivation_Dubois_Jordan.md    texte de la lettre (audit / champs « message » des formulaires)
    CV_accroche.txt                       accroche utilisée (audit)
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
from . import cover_letter, resume
from .pdf import PdfRenderer

log = logging.getLogger("jobbot.bundle")


@dataclass
class Bundle:
    folder: Path
    cv_pdf: Path
    letter_pdf: Path | None
    offer: JobOffer

    @property
    def letter_text(self) -> str:
        md = self.folder / (self.letter_pdf.stem + ".md") if self.letter_pdf else None
        return md.read_text(encoding="utf-8") if md and md.exists() else ""

    @property
    def info_text(self) -> str:
        path = self.folder / "infos_offre.txt"
        return path.read_text(encoding="utf-8") if path.exists() else ""


def next_folder(outputs_dir: Path, offer: JobOffer) -> Path:
    outputs_dir.mkdir(parents=True, exist_ok=True)
    numbers = [int(m.group(1)) for p in outputs_dir.iterdir()
               if p.is_dir() and (m := re.match(r"(\d+)_", p.name))]
    number = max(numbers, default=0) + 1
    name = f"{number:02d}_{slugify(offer.company, 20) or 'entreprise'}_{slugify(clean_job_title(offer.title), 30) or 'offre'}"
    return outputs_dir / name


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
    lines.append(f"GÉNÉRÉ LE : {today.strftime('%d/%m/%Y')}")
    if flags:
        lines += ["", "POINTS D'ATTENTION (à vérifier avant d'envoyer) :"] + [f"  - {f}" for f in flags]
    lines += ["", "--- EXTRAIT DE L'ANNONCE ---", truncate(offer.description, 1800)]
    return "\n".join(lines) + "\n"


def generate_bundle(offer: JobOffer, *, llm: LLMClient | None, settings: Settings, profile: Profile,
                    master_md: str, renderer: PdfRenderer, today: date | None = None) -> Bundle:
    """Génère le dossier complet d'une offre. Lève DocumentError si une page A4 est impossible."""
    today = today or date.today()
    profile = profile.for_kind(offer.kind)      # stage : objectif, dates et contrat du stage
    folder = next_folder(settings.outputs_dir, offer)
    folder.mkdir(parents=True, exist_ok=True)
    flags = list(offer.flags)

    # 1. CV : seule l'accroche change
    accroche, accroche_flags = resume.tailor_accroche(llm, offer, master_md, profile.facts_text(),
                                                      goal=profile.search_goal)
    flags += accroche_flags
    cv_md = resume.replace_accroche(master_md, accroche)
    cv_pdf = folder / f"CV_{profile.file_suffix}.pdf"
    cv_layout = renderer.render(resume.render_cv_html(cv_md, f"CV - {profile.full_name}"), cv_pdf)
    (folder / "CV_accroche.txt").write_text(accroche + "\n", encoding="utf-8")

    # 2. Lettre de motivation
    paragraphs, letter_flags = cover_letter.write_letter(llm, offer, master_md, profile, settings.letter_template_path)
    flags += letter_flags
    letter_pdf = folder / f"Lettre_Motivation_{profile.file_suffix}.pdf"
    letter_html = cover_letter.render_letter_html(offer, profile, paragraphs, today)
    letter_layout = renderer.render(letter_html, letter_pdf, fs_range=(9.5, 12.0), fill_page=False)
    (folder / f"Lettre_Motivation_{profile.file_suffix}.md").write_text("\n\n".join(paragraphs) + "\n", encoding="utf-8")

    # 3. Récapitulatif + données machine
    offer.flags = flags
    (folder / "infos_offre.txt").write_text(info_text(offer, flags, today), encoding="utf-8")
    (folder / "offre.json").write_text(json.dumps(offer.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Dossier %s : CV %s | lettre %s", folder.name, cv_layout, letter_layout)
    return Bundle(folder, cv_pdf, letter_pdf, offer)


def load_bundle(folder: Path) -> Bundle:
    """Recharge un dossier, y compris les anciens dossiers (sans offre.json) de l'ancien projet."""
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Dossier introuvable : {folder}")
    cvs = sorted(folder.glob("CV_*.pdf"))
    letters = sorted(folder.glob("Lettre_Motivation_*.pdf"))
    if not cvs:
        raise FileNotFoundError(f"Aucun CV_*.pdf dans {folder}")

    offer_json = folder / "offre.json"
    if offer_json.exists():
        offer = JobOffer.from_dict(json.loads(offer_json.read_text(encoding="utf-8")))
    else:  # ancien format : on retrouve l'URL dans infos_offre.txt
        info = folder / "infos_offre.txt"
        text = info.read_text(encoding="utf-8") if info.exists() else ""
        match = re.search(r"https?://\S+", text)
        if not match:
            raise FileNotFoundError(f"Aucune URL d'offre trouvée dans {info}")
        parts = folder.name.split("_", 2)
        offer = JobOffer(
            url=match.group(0).strip(), source="ancien dossier",
            company=parts[1].replace("-", " ") if len(parts) > 1 else "",
            title=parts[2].replace("-", " ") if len(parts) > 2 else folder.name,
        )
    return Bundle(folder, cvs[0].resolve(), letters[0].resolve() if letters else None, offer)
