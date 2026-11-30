"""Test de bout en bout du dépôt (étape 4) sur une fausse page de candidature locale, dans un vrai Chromium."""

from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from jobbot.documents.bundle import Bundle
from jobbot.models import JobOffer
from jobbot.submission.applier import Outcome, apply_to_offer

APPLY_PAGE = """
<html><body>
<h1>Développeur web - Alternance</h1>
<button id="apply" onclick="document.getElementById('step1').style.display='block'; this.style.display='none'">Postuler</button>

<div id="step1" style="display:none">
  <label for="fn">Prénom *</label><input id="fn" required>
  <label for="ln">Nom *</label><input id="ln" required>
  <label for="em">E-mail *</label><input id="em" type="email" required>
  <label for="cv">Votre CV *</label><input id="cv" type="file" required>
  <label for="lm">Lettre de motivation</label><input id="lm" type="file">
  <button id="next" onclick="document.getElementById('step1').style.display='none'; document.getElementById('step2').style.display='block'">Suivant</button>
</div>

<div id="step2" style="display:none">
  <label><input type="checkbox" id="rgpd" required> J'accepte la politique de confidentialité</label>
  <label for="extra">Numéro de dossier interne</label><input id="extra">
  <button id="send" onclick="document.body.innerHTML = '<p>Merci pour votre candidature</p>'">Envoyer ma candidature</button>
</div>
</body></html>
"""

CLOSED_PAGE = "<html><body><h1>Offre</h1><p>Cette offre n'est plus disponible.</p></body></html>"

REQUIRED_UNKNOWN_PAGE = """
<html><body><div id="s"><label for="x">Numéro de sécurité sociale *</label><input id="x" required>
<button>Envoyer ma candidature</button></div></body></html>
"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        yield b
        b.close()


def make_bundle(tmp_path: Path, page_html: str) -> Bundle:
    html_file = tmp_path / "offre.html"
    html_file.write_text(page_html, encoding="utf-8")
    cv, lm = tmp_path / "CV_Doe_Jane.pdf", tmp_path / "Lettre_Motivation_Doe_Jane.pdf"
    cv.write_bytes(b"%PDF-1.4 cv")
    lm.write_bytes(b"%PDF-1.4 lm")
    (tmp_path / "Lettre_Motivation_Doe_Jane.md").write_text("Texte de la lettre.", encoding="utf-8")
    offer = JobOffer(url=html_file.as_uri(), title="Développeur web", company="Globex")
    return Bundle(tmp_path, cv, lm, offer)


def run(browser, bundle, settings, profile, master_md, *, submit=True, answers=()):
    prompts, replies = [], list(answers)

    def fake_input(prompt=""):
        prompts.append(prompt)
        return replies.pop(0) if replies else ""

    context = browser.new_context()
    try:
        result = apply_to_offer(context, bundle, llm=None, profile=profile, settings=settings,
                                master_md=master_md, submit=submit, input_fn=fake_input)
    finally:
        context.close()
    return result, prompts


def test_depot_complet_en_deux_etapes(browser, tmp_path, settings, profile, master_md):
    bundle = make_bundle(tmp_path, APPLY_PAGE)
    result, prompts = run(browser, bundle, settings, profile, master_md)
    assert result.outcome == Outcome.SENT, result.note
    assert prompts == []                                     # aucune pause manuelle nécessaire
    assert (tmp_path / "avant_envoi.png").exists()           # preuve visuelle enregistrée


def test_mode_no_submit_remplit_mais_nenvoie_pas(browser, tmp_path, settings, profile, master_md):
    bundle = make_bundle(tmp_path, APPLY_PAGE)
    result, prompts = run(browser, bundle, settings, profile, master_md, submit=False)
    assert result.outcome == Outcome.FILLED
    assert any("RIEN n'a été envoyé" in p for p in prompts)


def test_offre_fermee_est_ignoree(browser, tmp_path, settings, profile, master_md):
    bundle = make_bundle(tmp_path, CLOSED_PAGE)
    result, _ = run(browser, bundle, settings, profile, master_md)
    assert result.outcome == Outcome.SKIPPED and "fermée" in result.note


def test_champ_obligatoire_inconnu_declenche_une_pause_puis_abandon(browser, tmp_path, settings, profile, master_md):
    bundle = make_bundle(tmp_path, REQUIRED_UNKNOWN_PAGE)
    result, prompts = run(browser, bundle, settings, profile, master_md, answers=["s"])
    assert result.outcome == Outcome.SKIPPED
    assert any("tape 's' pour abandonner" in p for p in prompts)   # la pause manuelle a bien été proposée
