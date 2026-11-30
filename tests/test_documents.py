"""Tests de la génération de documents (PDF réels via Chromium headless)."""

from datetime import date
from pathlib import Path

import pytest

from jobbot.documents import bundle as bundle_mod
from jobbot.documents import cover_letter, guard, resume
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


GOOD_ACCROCHE = ("Étudiante en B2 d'informatique à Efrei Paris, j'ai une première expérience full-stack acquise en stage "
                 "avec HTML, CSS, JavaScript, PHP et MySQL. Je souhaite rejoindre Globex en alternance comme "
                 "développeuse web, à partir de 09/2027, en Île-de-France.")


def test_remplacement_de_laccroche_conserve_le_reste():
    new = resume.replace_accroche(MASTER, "Nouvelle accroche.")
    assert "Nouvelle accroche." in new and "Étudiante en B2" not in new
    for kept in ("## EXPÉRIENCE PROFESSIONNELLE", "Refonte du site", "## COMPÉTENCES TECHNIQUES", "# Jane DOE"):
        assert kept in new


def test_lien_markdown_rendu_en_lien_cliquable():
    html_body = resume.md_to_html_body(
        "# Jane DOE\nTitre\nParis | LinkedIn: [https://www.linkedin.com/in/jane/](https://www.linkedin.com/in/jane/)\n"
    )
    assert '<a href="https://www.linkedin.com/in/jane/">https://www.linkedin.com/in/jane/</a>' in html_body
    assert "](" not in html_body


def test_cv_maitre_avec_bom_windows(tmp_path: Path):
    from jobbot.settings import load_resume_master
    path = tmp_path / "cv.md"
    path.write_bytes("﻿# Jane DOE\r\nTitre\r\n".encode("utf-8"))
    settings = Settings(**{**Settings.from_env(tmp_path).__dict__, "resume_master_path": path})
    md = load_resume_master(settings)
    assert resume.md_to_html_body(md).startswith("<h1>Jane DOE</h1>")


def test_get_accroche():
    assert resume.get_accroche(MASTER).startswith("Étudiante en B2")


def test_accroche_valide_est_acceptee():
    llm = FakeLLM(GOOD_ACCROCHE)
    text, flags = resume.tailor_accroche(llm, OFFER, MASTER, "")
    assert text == GOOD_ACCROCHE and flags == []


def test_accroche_avec_techno_inventee_est_refusee_puis_corrigee():
    bad = GOOD_ACCROCHE.replace("PHP et MySQL", "PHP, React et Docker")
    llm = FakeLLM(bad, GOOD_ACCROCHE)
    text, flags = resume.tailor_accroche(llm, OFFER, MASTER, "")
    assert text == GOOD_ACCROCHE and len(llm.prompts) == 2
    assert "react" in llm.prompts[1].lower() and "REFUSÉE" in llm.prompts[1]


def test_accroche_jamais_conforme_retombe_sur_celle_du_cv_maitre():
    bad = GOOD_ACCROCHE.replace("PHP et MySQL", "Docker et Kubernetes")
    llm = FakeLLM(bad, bad, bad)
    text, flags = resume.tailor_accroche(llm, OFFER, MASTER, "")
    assert text == resume.get_accroche(MASTER) and flags


def test_offre_masquee_dans_le_prompt():
    llm = FakeLLM(GOOD_ACCROCHE)
    resume.tailor_accroche(llm, OFFER, MASTER, "")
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


def test_cv_une_page_bien_remplie(tmp_path: Path):
    out = tmp_path / "cv.pdf"
    with PdfRenderer() as renderer:
        info = renderer.render(resume.render_cv_html(MASTER, "CV"), out)
    assert count_pages(out) == 1 and info["font_pt"] >= 7.5


def test_contenu_trop_long_leve_une_erreur(tmp_path: Path):
    long_md = MASTER + "\n".join(f"- Ligne {i} avec un texte assez long pour occuper de la place sur la page" for i in range(400))
    with PdfRenderer() as renderer:
        with pytest.raises(DocumentError):
            renderer.render(resume.render_cv_html(long_md, "CV"), tmp_path / "cv.pdf")


def test_generation_dun_dossier_complet_et_rechargement(tmp_path: Path):
    template = tmp_path / "modele.txt"
    template.write_text("Je suis intéressée par {company}.\n\nMon stage en PHP.\n\nMerci, {title}.", encoding="utf-8")
    settings = Settings.from_env(tmp_path)
    settings = Settings(**{**settings.__dict__, "letter_template_path": template, "outputs_dir": tmp_path / "out"})
    with PdfRenderer() as renderer:
        b = bundle_mod.generate_bundle(OFFER, llm=None, settings=settings, profile=PROFILE, master_md=MASTER,
                                       renderer=renderer, today=date(2026, 11, 28))
    assert b.folder.name.startswith("01_globex_")
    assert b.cv_pdf.name == "CV_Doe_Jane.pdf" and b.letter_pdf.name == "Lettre_Motivation_Doe_Jane.pdf"
    assert count_pages(b.cv_pdf) == 1 and count_pages(b.letter_pdf) == 1
    assert "https://example.com/1" in b.info_text
    reloaded = bundle_mod.load_bundle(b.folder)
    assert reloaded.offer.url == OFFER.url and reloaded.cv_pdf.exists()


def test_chargement_dun_ancien_dossier_sans_offre_json(tmp_path: Path):
    old = tmp_path / "03_Finastra_Developer-Apprentice"
    old.mkdir()
    (old / "infos_offre.txt").write_text("Offre\nLien : https://www.linkedin.com/jobs/view/123456789\n", encoding="utf-8")
    (old / "CV_Dubois_Jordan.pdf").write_bytes(b"%PDF-1.4")
    (old / "Lettre_Motivation_Dubois_Jordan.pdf").write_bytes(b"%PDF-1.4")
    b = bundle_mod.load_bundle(old)
    assert b.offer.url.endswith("123456789") and b.offer.company == "Finastra" and b.letter_pdf is not None
