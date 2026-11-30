"""ÉTAPE 4 : dépôt automatique d'une candidature, APRÈS ta validation des PDF (étape 3).

Déroulé pour une offre :
    ouvrir l'offre -> cookies -> connexion LinkedIn si nécessaire -> clic(s) « Postuler »
    -> création de compte Workday si demandée -> pour chaque étape du formulaire :
       téléverser CV + lettre, remplir les champs, cliquer « Suivant »
    -> vérification des champs obligatoires -> capture d'écran -> clic final « Envoyer ».

Filets de sécurité :
* `submit=False` (option --no-submit) remplit tout mais NE clique PAS sur Envoyer : idéal pour
  tester le bot sur une offre.
* Si le bot est bloqué (champ obligatoire inconnu, captcha, étape non reconnue), il se met en
  pause et te laisse terminer à la main, puis te demande si la candidature est partie.
* Le bouton d'envoi final n'est cherché que parmi des libellés précis (jamais un « submit » générique).
* Une capture `avant_envoi.png` est enregistrée dans le dossier de l'offre.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from playwright.sync_api import BrowserContext, Page

from ..documents.bundle import Bundle
from ..llm import LLMClient
from ..profile import Profile
from ..settings import Settings
from . import forms, linkedin_auth
from .page_utils import accept_cookies, any_phrase, body_text, click_first_visible

log = logging.getLogger("jobbot.applier")

MAX_STEPS = 10

APPLY_SELECTORS = (
    "button.jobs-apply-button", "[data-automation-id='adventureButton']",
    "button:has-text('Candidature simplifiée')", "button:has-text('Easy Apply')",
    "a:has-text('Postuler sur le site')", "a:has-text('Apply on company site')",
    "button:has-text('Postuler')", "a:has-text('Postuler')",
    "button:has-text('Apply Now')", "a:has-text('Apply Now')",
    "button:has-text('Apply')", "a:has-text('Apply')",
)
WORKDAY_CHOICE_SELECTORS = (  # on préfère « manuellement » : plus prévisible que l'autoremplissage
    "[data-automation-id='applyManually']", "a:has-text('Postuler manuellement')", "a:has-text('Apply Manually')",
    "[data-automation-id='autofillWithResume']", "a:has-text('Remplir automatiquement avec mon CV')",
    "a:has-text('Autofill with Resume')",
)
NEXT_SELECTORS = (
    "button[aria-label='Passez à l’étape suivante']", "button[aria-label='Continue to next step']",
    "button[data-automation-id='pageFooterNextButton']", "button:has-text('Enregistrer et continuer')",
    "button:has-text('Save and Continue')", "button:has-text('Suivant')", "button:has-text('Next')",
    "button:has-text('Continuer')", "button:has-text('Continue')",
    "button:has-text('Vérifier')", "button:has-text('Review')",
)
SUBMIT_SELECTORS = (  # libellés d'envoi FINAL uniquement
    "button[aria-label='Envoyer la candidature']", "button[aria-label='Submit application']",
    "button:has-text('Envoyer la candidature')", "button:has-text('Envoyer ma candidature')",
    "button:has-text('Submit application')", "button:has-text('Submit Application')",
    "button[data-automation-id='pageFooterNextButton']:has-text('Submit')",
    "button[data-automation-id='pageFooterNextButton']:has-text('Envoyer')",
    "button:has-text('Envoyer')", "button:has-text('Submit')",
)
FINAL_WORDS = ("submit", "envoyer la candidature", "envoyer ma candidature", "submit application", "envoyer")
SUCCESS_PHRASES = (
    "candidature envoyee", "candidature a bien ete envoyee", "bien ete envoyee", "merci pour votre candidature",
    "application submitted", "thank you for applying", "your application was sent", "votre candidature a ete transmise",
    "candidature transmise",
)
CLOSED_PHRASES = (
    "n'est plus disponible", "n'est plus en ligne", "offre expiree", "no longer accepting applications",
    "no longer available", "job is closed", "offre pourvue", "cette offre a expire",
)


class Outcome(str, Enum):
    SENT = "sent"          # candidature envoyée
    FILLED = "filled"      # formulaire rempli, envoi volontairement non effectué (--no-submit)
    SKIPPED = "skipped"    # offre fermée ou abandon volontaire
    FAILED = "failed"      # le bot n'a pas pu aller au bout


@dataclass
class ApplyResult:
    outcome: Outcome
    note: str = ""


def _latest_page(context: BrowserContext, fallback: Page) -> Page:
    return context.pages[-1] if context.pages else fallback


def click_apply_chain(context: BrowserContext, page: Page, settings: Settings,
                      input_fn: Callable[[str], str]) -> Page:
    """Enchaîne « Postuler » puis les écrans intermédiaires (ex. LinkedIn -> site -> Workday)."""
    for _ in range(3):
        clicked = False
        pages_before = len(context.pages)
        label = click_first_visible(page, APPLY_SELECTORS)
        if label:
            clicked = True
            print(f"  -> Clic sur : {label!r}")
            page.wait_for_timeout(2800)
            if len(context.pages) > pages_before:       # l'offre s'ouvre dans un nouvel onglet
                page = _latest_page(context, page)
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=15000)
                except Exception:
                    pass
                page.wait_for_timeout(1500)
            accept_cookies(page)
            linkedin_auth.ensure_linkedin_login(page, settings, input_fn=input_fn)
        choice = click_first_visible(page, WORKDAY_CHOICE_SELECTORS, settle_ms=300)
        if choice:
            clicked = True
            print(f"  -> Workday : {choice!r}")
            page.wait_for_timeout(2200)
        if not clicked:
            break
    return page


def handle_workday_account(page: Page, settings: Settings, input_fn: Callable[[str], str]) -> None:
    """Création de compte / connexion Workday. Identifiants : ATS_EMAIL et ATS_PASSWORD du .env."""
    if "myworkdayjobs.com" not in page.url:
        return
    if page.locator("input[type='password']").count() == 0:
        return

    email = settings.ats_email
    password = settings.ats_password
    if email and password:
        try:
            link = page.locator("[data-automation-id='createAccountLink'], button:has-text('Créer un compte'), "
                                "button:has-text('Create Account')").first
            if page.locator("input[type='password']").count() == 1 and link.is_visible():
                link.click()
                page.wait_for_timeout(1500)
            pwds = page.locator("input[type='password']")
            if pwds.count() >= 2:
                page.locator("input[data-automation-id='email'], input[type='email'], input[type='text']").first.fill(email)
                pwds.nth(0).fill(password)
                pwds.nth(1).fill(password)
                checkbox = page.locator("input[type='checkbox']").first
                if checkbox.is_visible() and not checkbox.is_checked():
                    checkbox.check(force=True)
                page.locator("[data-automation-id='createAccountSubmitButton'], "
                             "button:has-text('Créer un compte'), button:has-text('Create Account')").first.click()
                print(f"  -> Création du compte Workday envoyée ({email}).")
                page.wait_for_timeout(3000)
        except Exception:
            print("  -> Formulaire de compte Workday non reconnu.")

    if page.locator("input[type='password']").count() > 0:   # toujours bloqué : à toi de jouer
        page.bring_to_front()
        print("\n[Workday] Termine la connexion ou la validation par e-mail dans Chromium.")
        while input_fn("Une fois sur le formulaire de candidature, tape 'ok' puis Entrée : ").strip().lower() != "ok":
            pass
        page.wait_for_timeout(1500)


def _click_next(page: Page) -> bool:
    """Clique « Suivant » sauf si le seul bouton visible est l'envoi final."""
    for selector in NEXT_SELECTORS:
        try:
            button = page.locator(selector).first
            if button.is_visible() and button.is_enabled():
                text = (button.inner_text() or "").strip().lower()
                if any(word in text for word in FINAL_WORDS):
                    return False
                button.scroll_into_view_if_needed()
                button.click()
                page.wait_for_timeout(2400)
                return True
        except Exception:
            continue
    return False


def apply_to_offer(
    context: BrowserContext, bundle: Bundle, *, llm: LLMClient | None, profile: Profile,
    settings: Settings, master_md: str, submit: bool = True,
    input_fn: Callable[[str], str] = input,
) -> ApplyResult:
    offer = bundle.offer
    profile = profile.for_kind(offer.kind)     # stage : dates et type de contrat du stage
    url = offer.apply_url or offer.url
    page = context.new_page()
    try:
        print(f"\nNavigation vers : {url}")
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
        accept_cookies(page)
        linkedin_auth.ensure_linkedin_login(page, settings, input_fn=input_fn)
        handle_workday_account(page, settings, input_fn)

        if any_phrase(body_text(page), CLOSED_PHRASES):
            return ApplyResult(Outcome.SKIPPED, "offre fermée ou expirée")

        page = click_apply_chain(context, page, settings, input_fn)
        handle_workday_account(page, settings, input_fn)

        total_filled, uploaded = 0, set()
        for step in range(1, MAX_STEPS + 1):
            linkedin_auth.ensure_linkedin_login(page, settings, input_fn=input_fn)
            handle_workday_account(page, settings, input_fn)
            print(f"Étape {step} : {page.url}")
            docs = forms.upload_documents(page, bundle.cv_pdf, bundle.letter_pdf)
            uploaded.update(docs)
            filled = forms.fill_form_step(page, llm, profile, letter=bundle.letter_text,
                                          title=offer.title, company=offer.company, master_md=master_md)
            filled += forms.fill_listboxes(page, llm, profile)
            total_filled += filled
            print(f"  -> fichiers joints : {docs or 'aucun'} | champs remplis : {filled}")
            if not _click_next(page):
                break

        # --- Vérifications avant envoi ------------------------------------
        missing = forms.missing_required(page, forms.dialog_scope(page))
        if missing:
            page.bring_to_front()
            print("\nChamps obligatoires encore vides : " + " | ".join(missing))
            answer = input_fn("Complète-les dans Chromium puis appuie sur Entrée (ou tape 's' pour abandonner cette offre) : ")
            if answer.strip().lower() == "s":
                return ApplyResult(Outcome.SKIPPED, "abandonné par l'utilisateur (champs manquants)")

        try:
            page.screenshot(path=str(bundle.folder / "avant_envoi.png"), full_page=True)
        except Exception:
            pass

        if not submit:
            page.bring_to_front()
            input_fn("\n[Mode test --no-submit] Formulaire rempli, RIEN n'a été envoyé. Regarde le résultat puis appuie sur Entrée : ")
            return ApplyResult(Outcome.FILLED, f"{total_filled} champs remplis, envoi non effectué")

        # --- Envoi final ---------------------------------------------------
        label = click_first_visible(page, SUBMIT_SELECTORS, settle_ms=500)
        sent = False
        if label:
            print(f"  -> Clic sur le bouton final : {label!r}")
            page.wait_for_timeout(4500)
            sent = any_phrase(body_text(page), SUCCESS_PHRASES)
        if sent:
            return ApplyResult(Outcome.SENT, "confirmation affichée par le site")

        page.bring_to_front()
        print("\nLe bot n'a pas pu confirmer l'envoi" + ("" if label else " (bouton final introuvable)") + ".")
        answer = input_fn("Termine à la main si besoin. La candidature est-elle bien partie ? [o/n] : ")
        if answer.strip().lower() in ("o", "oui", "y", "yes"):
            return ApplyResult(Outcome.SENT, "confirmé par l'utilisateur")
        return ApplyResult(Outcome.FAILED, "envoi non confirmé")
    except Exception as exc:
        log.exception("Erreur pendant le dépôt")
        return ApplyResult(Outcome.FAILED, f"erreur : {exc}")
    finally:
        try:
            page.close()
        except Exception:
            pass
