"""Barrière de connexion LinkedIn (étape 4) : session persistante + identifiants du .env.

Ordre de priorité :
1. la session déjà enregistrée dans `.playwright_session/` (aucune saisie) ;
2. LINKEDIN_EMAIL / LINKEDIN_PASSWORD du fichier .env ;
3. si LinkedIn demande un code, un captcha ou une vérification : pause UNIQUE, tu valides
   à la main dans la fenêtre, tape « ok », et la session est mémorisée pour les fois suivantes.

Le mot de passe n'est jamais affiché ni écrit dans un fichier.
"""

from __future__ import annotations

from typing import Callable

from playwright.sync_api import BrowserContext, Page

from ..settings import Settings

LOGIN_MARKERS = ("/login", "/uas/login", "authwall", "/checkpoint", "session_redirect")
DISMISS_SELECTORS = (
    "button.modal__dismiss", "button[aria-label='Ignorer']", "button[aria-label='Dismiss']",
    "button[aria-label='Fermer']", "section.modal button:has-text('Ignorer')",
)


def needs_login(page: Page) -> bool:
    if "linkedin.com" not in page.url:
        return False
    if any(marker in page.url for marker in LOGIN_MARKERS):
        return True
    try:
        return page.locator("input[type='password']").first.is_visible()
    except Exception:
        return False


def dismiss_guest_modals(page: Page) -> None:
    for selector in DISMISS_SELECTORS:
        try:
            button = page.locator(selector).first
            if button.is_visible():
                button.click()
                page.wait_for_timeout(500)
        except Exception:
            continue


def ensure_linkedin_login(page: Page, settings: Settings, *, input_fn: Callable[[str], str] = input) -> bool:
    """S'assure que la page n'est plus derrière le mur de connexion. Retourne True si connecté."""
    if "linkedin.com" not in page.url:
        return True
    dismiss_guest_modals(page)
    if not needs_login(page):
        return True

    # Écran « Rejoindre LinkedIn » : cliquer sur « S'identifier » pour afficher le formulaire.
    try:
        link = page.locator("a:has-text('S’identifier'), a:has-text(\"S'identifier\"), a:has-text('Sign in')").first
        if not page.locator("input[type='password']").first.is_visible() and link.is_visible():
            link.click()
            page.wait_for_timeout(1500)
    except Exception:
        pass

    if settings.linkedin_email and settings.linkedin_password:
        try:
            page.locator("input#username, input[name='session_key'], input[type='email'], input[type='text']").first.fill(
                settings.linkedin_email)
            page.locator("input#password, input[name='session_password'], input[type='password']").first.fill(
                settings.linkedin_password)
            page.locator("button[type='submit']").first.click()
            print("  -> Connexion LinkedIn envoyée…")
            page.wait_for_timeout(4000)
        except Exception:
            print("  -> Formulaire de connexion LinkedIn non reconnu.")

    if needs_login(page):
        page.bring_to_front()
        print("\n[LinkedIn] Connexion ou vérification de sécurité nécessaire.")
        print("Termine-la à la main dans la fenêtre Chromium (elle sera mémorisée pour les prochaines fois).")
        while input_fn("Une fois connecté, tape 'ok' puis Entrée : ").strip().lower() != "ok":
            pass
        page.wait_for_timeout(1500)
    return not needs_login(page)


def interactive_login(context: BrowserContext, *, input_fn: Callable[[str], str] = input) -> None:
    """Commande `login linkedin` : ouvre LinkedIn pour te connecter une fois pour toutes."""
    page = context.pages[0] if context.pages else context.new_page()
    page.goto("https://www.linkedin.com/login")
    print("Connecte-toi à LinkedIn dans la fenêtre Chromium (code / captcha inclus).")
    input_fn("Quand tu vois ton fil d'actualité, appuie sur Entrée ici pour enregistrer la session : ")
