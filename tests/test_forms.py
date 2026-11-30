"""Tests du remplissage de formulaires dans un vrai Chromium headless (page HTML locale)."""

import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobbot.submission import forms

PAGE = """
<html><body>
<form>
  <label for="fn">Prénom *</label><input id="fn" name="first" required>
  <label for="ln">Nom *</label><input id="ln" name="last" required>
  <label for="em">Adresse e-mail *</label><input id="em" type="email" required>
  <label for="tel">Téléphone</label><input id="tel" type="tel">
  <label for="ci">Ville</label><input id="ci">
  <label for="cp">Code postal</label><input id="cp">
  <label for="co">Pays</label><select id="co"><option>Choisir</option><option>Belgique</option><option>France</option></select>
  <label for="ent">Nom de l'entreprise actuelle</label><input id="ent">
  <label for="why">Pourquoi voulez-vous nous rejoindre ? *</label><textarea id="why" required></textarea>
  <label for="sal">Prétentions salariales *</label><input id="sal" required>
  <label><input type="checkbox" id="rgpd" required> J'accepte la politique de confidentialité</label>
  <label><input type="checkbox" id="news"> Je souhaite recevoir la newsletter et des offres</label>
  <label for="cv">Votre CV</label><input type="file" id="cv">
  <label for="lm">Lettre de motivation</label><input type="file" id="lm">
</form></body></html>
"""


class FakeLLM:
    """Répond au prompt de remplissage : un texte pour la zone « pourquoi », SKIP pour le salaire."""
    def __init__(self, why_answer="J'aime le développement web et je veux apprendre en équipe."):
        self.why_answer = why_answer
        self.seen_labels = []

    def complete_json(self, prompt, **kwargs):
        answers = {}
        for idx, label in re.findall(r'"i": (\d+), "label": "([^"]*)"', prompt):
            self.seen_labels.append(label)
            if "pourquoi" in label.lower():
                answers[idx] = self.why_answer
            else:
                answers[idx] = "SKIP"
        return answers


@pytest.fixture(scope="module")
def browser_page():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        yield page
        browser.close()


def fresh(page):
    page.set_content(PAGE)
    return page


def test_regles_deterministes(browser_page, profile, master_md):
    page = fresh(browser_page)
    filled = forms.fill_form_step(page, None, profile, letter="", title="Dev", company="Globex", master_md=master_md)
    assert filled >= 7
    values = {i: page.input_value(f"#{i}") for i in ("fn", "ln", "em", "tel", "ci", "cp", "co", "ent", "why")}
    assert values["fn"] == "Jane" and values["ln"] == "Doe" and values["em"] == "jane@example.com"
    assert values["tel"] == "07 00 00 00 00" and values["ci"] == "Villejuif" and values["cp"] == "94800"
    assert values["co"] == "France"
    assert values["ent"] == ""                       # « Nom de l'entreprise » n'est PAS le nom de famille
    assert page.is_checked("#rgpd") is True          # consentement confidentialité : coché
    assert page.is_checked("#news") is False         # newsletter : jamais cochée


def test_llm_remplit_le_reste_et_les_champs_inconnus_restent_vides(browser_page, profile, master_md):
    page = fresh(browser_page)
    llm = FakeLLM()
    forms.fill_form_step(page, llm, profile, letter="Ma lettre", title="Dev", company="Globex", master_md=master_md)
    assert "développement web" in page.input_value("#why")
    assert page.input_value("#sal") == ""            # le LLM a répondu SKIP : on n'invente rien
    assert not any("Prénom" in label for label in llm.seen_labels)   # déjà rempli par les règles : pas envoyé au LLM
    assert forms.missing_required(page) == ["Prétentions salariales *"]


def test_reponse_ia_avec_techno_inventee_est_ignoree(browser_page, profile, master_md):
    page = fresh(browser_page)
    llm = FakeLLM(why_answer="Je maîtrise Kubernetes, Docker et React depuis plusieurs années déjà.")
    forms.fill_form_step(page, llm, profile, letter="", title="Dev", company="Globex", master_md=master_md)
    assert page.input_value("#why") == ""


def test_champs_deja_remplis_ne_sont_pas_ecrases(browser_page, profile, master_md):
    page = fresh(browser_page)
    page.fill("#fn", "Autre")
    forms.fill_form_step(page, None, profile, letter="", title="Dev", company="Globex", master_md=master_md)
    assert page.input_value("#fn") == "Autre"


def test_televersement_cv_et_lettre(browser_page, tmp_path: Path):
    page = fresh(browser_page)
    cv, lm = tmp_path / "CV_X.pdf", tmp_path / "Lettre_X.pdf"
    cv.write_bytes(b"%PDF-1.4 cv")
    lm.write_bytes(b"%PDF-1.4 lm")
    uploaded = forms.upload_documents(page, cv, lm)
    assert sorted(uploaded) == ["CV_X.pdf", "Lettre_X.pdf"]
    assert page.eval_on_selector("#cv", "el => el.files[0].name") == "CV_X.pdf"
    assert page.eval_on_selector("#lm", "el => el.files[0].name") == "Lettre_X.pdf"


def test_champs_obligatoires_manquants_apres_remplissage_complet(browser_page, profile, master_md):
    page = fresh(browser_page)
    forms.fill_form_step(page, FakeLLM(), profile, letter="", title="Dev", company="Globex", master_md=master_md)
    page.fill("#sal", "selon grille")
    assert forms.missing_required(page) == []
