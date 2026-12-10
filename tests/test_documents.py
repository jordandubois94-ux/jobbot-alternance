"""Tests de la génération de documents (PDF réels via Chromium headless)."""

from datetime import date
from pathlib import Path

import pytest

from jobbot.documents import bundle as bundle_mod
from jobbot.documents import cover_letter, guard
from jobbot.documents.pdf import DocumentError, PdfRenderer, count_pages
from jobbot.models import JobOffer
from jobbot.profile import Profile
from jobbot.settings import Settings

MASTER = """# Jane DOE
Web Developer - Alternance à partir de 09/2027
Villejuif, France | 07 00 00 00 00 | jane@example.com

## RÉSUMÉ PROFESSIONNEL
Étudiante en B2 d'informatique à Efrei Paris avec une première expérience **Full-stack** : **HTML, CSS, JavaScript, PHP et MySQL**. Recherche une alternance en Île-de-France à partir de 09/2027.

## EXPÉRIENCE PROFESSIONNELLE

### Web Developer Intern - Acme | 05/2026 - 06/2026
- Refonte du site en **PHP** et **MySQL**
- 2 fonctionnalités métier

## COMPÉTENCES TECHNIQUES
- **Web :** HTML, CSS, JavaScript, PHP
"""

PROFILE = Profile({
    "personal": {"first_name": "Jane", "last_name": "Doe", "full_name": "Jane Doe", "email": "jane@example.com",
                 "phone": "+33 7 00 00 00 00", "city": "Villejuif", "postal_code": "94800"},
    "voice_notes": {"instructions": "Direct et concret."},
})
OFFER = JobOffer(url="https://example.com/1", title="Développeur Web (H/F) - Alternance", company="Globex",
                 location="Paris", description="Nous utilisons React, Docker et Kubernetes pour nos produits web.")


class FakeLLM:
    """LLM factice : renvoie les réponses prévues dans l'ordre."""
    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return self.answers.pop(0)


def test_offre_masquee_dans_le_prompt_de_la_lettre(tmp_path: Path):
    template = tmp_path / "modele.txt"
    template.write_text("Bonjour {company}.\n\nPoste {title}.\n\nÀ bientôt.", encoding="utf-8")
    llm = FakeLLM("x", "x", "x")
    cover_letter.write_letter(llm, OFFER, MASTER, PROFILE, template)
    prompt = llm.prompts[0]
    assert "Kubernetes" not in prompt and "Docker" not in prompt and "[techno]" in prompt


def test_lettre_valide_et_invalide():
    allowed = guard.allowed_tech(MASTER)
    good = ["Je suis étudiante à Efrei et je cherche une alternance chez Globex pour septembre 2027. " * 4,
            "Pendant mon stage j'ai refait un site avec PHP et MySQL. " * 6,
            "J'aimerais vous rencontrer et rejoindre Globex en alternance. " * 4]
    assert cover_letter.validate_paragraphs(good, OFFER, allowed, MASTER) == []
    bad = good[:2] + ["Je maîtrise Kubernetes et je veux rejoindre Globex. " * 4]
    assert any("kubernetes" in p for p in cover_letter.validate_paragraphs(bad, OFFER, allowed, MASTER))
    assert any("paragraphes" in p for p in cover_letter.validate_paragraphs(good[:2], OFFER, allowed, MASTER))


def test_lettre_retombe_sur_le_modele_si_llm_non_conforme(tmp_path: Path):
    template = tmp_path / "modele.txt"
    template.write_text("Bonjour {company}.\n\nPoste {title}.\n\nÀ bientôt chez {company}.", encoding="utf-8")
    llm = FakeLLM("texte trop court", "texte trop court", "texte trop court")
    paragraphs, flags = cover_letter.write_letter(llm, OFFER, MASTER, PROFILE, template)
    assert paragraphs[0] == "Bonjour Globex." and flags


def _letter_html(paragraphs):
    return cover_letter.render_letter_html(OFFER, PROFILE, paragraphs, date(2026, 12, 10))


def test_lettre_une_page(tmp_path: Path):
    out = tmp_path / "lettre.pdf"
    with PdfRenderer() as renderer:
        renderer.render(_letter_html(["Paragraphe un.", "Paragraphe deux.", "Paragraphe trois."]), out,
                        fs_range=(9.5, 12.0), fill_page=False)
    assert count_pages(out) == 1


def test_contenu_trop_long_leve_une_erreur(tmp_path: Path):
    long = ["Un texte assez long pour occuper beaucoup de place sur la page. " * 40] * 6
    with PdfRenderer() as renderer:
        with pytest.raises(DocumentError):
            renderer.render(_letter_html(long), tmp_path / "lettre.pdf", fs_range=(9.5, 12.0), fill_page=False)


def _settings(tmp_path: Path) -> Settings:
    template = tmp_path / "modele.txt"
    template.write_text("Je suis intéressée par {company}.\n\nMon stage en PHP.\n\nMerci, {title}.", encoding="utf-8")
    base = Settings.from_env(tmp_path)
    return Settings(**{**base.__dict__, "letter_template_path": template, "outputs_dir": tmp_path / "out"})


def test_dossier_du_jour_contient_lettre_pdf_et_txt(tmp_path: Path):
    settings = _settings(tmp_path)
    with PdfRenderer() as renderer:
        b = bundle_mod.generate_bundle(OFFER, llm=None, settings=settings, profile=PROFILE, master_md=MASTER,
                                       renderer=renderer, today=date(2026, 12, 10))
    assert b.folder.parent == tmp_path / "out" / "2026-12-10"
    assert b.folder.name.startswith("01_globex_")
    assert b.letter_pdf.name == "Lettre_Motivation_Doe_Jane.pdf" and count_pages(b.letter_pdf) == 1
    assert b.letter_txt.name == "Lettre_Motivation_Doe_Jane.txt"
    txt = b.letter_txt.read_text(encoding="utf-8")
    assert txt.startswith("Madame, Monsieur,") and "Je suis intéressée par Globex." in txt and "Jane Doe" in txt
    assert not list(b.folder.glob("CV_*"))
    assert "https://example.com/1" in (b.folder / "infos_offre.txt").read_text(encoding="utf-8")
    reloaded = bundle_mod.load_bundle(b.folder)
    assert reloaded.offer.url == OFFER.url and reloaded.letter_text == txt


def test_deuxieme_dossier_du_jour_continue_la_numerotation(tmp_path: Path):
    settings = _settings(tmp_path)
    with PdfRenderer() as renderer:
        kw = dict(llm=None, settings=settings, profile=PROFILE, master_md=MASTER, renderer=renderer,
                  today=date(2026, 12, 10))
        bundle_mod.generate_bundle(OFFER, **kw)
        second = bundle_mod.generate_bundle(OFFER, **kw)
    assert second.folder.name.startswith("02_")


def test_dossier_introuvable(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        bundle_mod.load_bundle(tmp_path / "absent")


def test_echec_apres_la_lettre_ne_laisse_pas_de_dossier(tmp_path: Path, monkeypatch):
    settings = _settings(tmp_path)

    def boom(*a, **k):
        raise OSError("disque plein")

    monkeypatch.setattr(bundle_mod, "info_text", boom)
    with PdfRenderer() as renderer:
        with pytest.raises(OSError):
            bundle_mod.generate_bundle(OFFER, llm=None, settings=settings, profile=PROFILE, master_md=MASTER,
                                       renderer=renderer, today=date(2026, 12, 10))
    assert list((tmp_path / "out" / "2026-12-10").iterdir()) == []
