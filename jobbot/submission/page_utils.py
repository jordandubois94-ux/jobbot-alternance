"""Petites fonctions Playwright réutilisées par la connexion, les formulaires et le dépôt."""

from __future__ import annotations

from typing import Iterable

from playwright.sync_api import Page

from ..textutils import norm

COOKIE_SELECTORS = (
    "#didomi-notice-agree-button", "#hw-cc-notice-accept-btn", "#axeptio_btn_acceptAll",
    "button#onetrust-accept-btn-handler", "button[data-automation-id='legalNoticeAcceptButton']",
    "button[action-type='ACCEPT']", "button:has-text('Tout accepter')",
    "button:has-text('Accepter et fermer')", "button:has-text('Accept all')",
    "button:has-text('Accept Cookies')", "button:has-text('Accepter')",
)


def click_first_visible(page: Page, selectors: Iterable[str], *, settle_ms: int = 800) -> str | None:
    """Clique le premier sélecteur visible. Retourne son libellé (ou None si rien n'est cliquable).

    Deux passes : certaines pages affichent leurs boutons avec un léger délai.
    """
    selectors = list(selectors)
    for attempt in range(2):
        for selector in selectors:
            try:
                button = page.locator(selector).first
                if button.is_visible() and button.is_enabled():
                    label = (button.inner_text() or button.get_attribute("aria-label") or selector).strip()
                    button.scroll_into_view_if_needed()
                    button.click()
                    return label
            except Exception:
                continue
        if attempt == 0:
            page.wait_for_timeout(settle_ms)
    return None


def accept_cookies(page: Page) -> None:
    for selector in COOKIE_SELECTORS:
        try:
            button = page.locator(selector).first
            if button.is_visible():
                button.click()
                page.wait_for_timeout(400)
                return
        except Exception:
            continue


def body_text(page: Page) -> str:
    try:
        return norm(page.inner_text("body"))
    except Exception:
        return ""


def any_phrase(text: str, phrases: Iterable[str]) -> bool:
    return any(phrase in text for phrase in phrases)
