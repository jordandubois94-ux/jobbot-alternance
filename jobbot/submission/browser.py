"""Navigateur Chromium persistant : les connexions (LinkedIn, Workday…) survivent entre les exécutions."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from playwright.sync_api import BrowserContext, sync_playwright

from ..settings import Settings


@contextmanager
def persistent_context(settings: Settings, *, headless: bool = False) -> Iterator[BrowserContext]:
    """Ouvre Chromium avec le profil `.playwright_session/` (cookies et sessions conservés)."""
    settings.browser_profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            user_data_dir=str(settings.browser_profile_dir),
            headless=headless,
            viewport={"width": 1366, "height": 880},
            locale="fr-FR",
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
        )
        try:
            yield context
        finally:
            context.close()
