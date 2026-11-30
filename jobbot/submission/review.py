"""ÉTAPE 3 : validation humaine obligatoire avant tout dépôt.

Les 2 PDF (CV + lettre) s'ouvrent dans le navigateur ; tu les relis, puis tu réponds dans le terminal.
Rien n'est envoyé tant que tu n'as pas répondu « o ».
"""

from __future__ import annotations

import os
import sys
from typing import Callable

from playwright.sync_api import BrowserContext

from ..documents.bundle import Bundle

YES, NO, QUIT = "yes", "no", "quit"


def _open_pdf(context: BrowserContext, path) -> object | None:
    """Ouvre un PDF dans un onglet Chromium (visionneuse intégrée, mode fenêtré)."""
    page = context.new_page()
    try:
        page.goto(path.resolve().as_uri())
        return page
    except Exception:
        page.close()
        if sys.platform == "win32":  # repli : lecteur PDF par défaut de Windows
            os.startfile(str(path))  # type: ignore[attr-defined]
        return None


def review_documents(context: BrowserContext, bundle: Bundle, *, input_fn: Callable[[str], str] = input) -> str:
    """Retourne YES (déposer), NO (passer à l'offre suivante) ou QUIT (tout arrêter)."""
    recap = bundle.info_text.split("--- EXTRAIT")[0].rstrip()
    print("\n" + "=" * 24 + " VÉRIFICATION DES DOCUMENTS " + "=" * 24)
    print(recap or bundle.offer.title)
    print("=" * 76)
    print(f"Dossier : {bundle.folder}")

    tabs = [_open_pdf(context, bundle.cv_pdf)]
    if bundle.letter_pdf:
        tabs.append(_open_pdf(context, bundle.letter_pdf))
    print("\nLe CV et la lettre de motivation sont ouverts dans le navigateur. Relis la mise en page et le texte.")

    decision = NO
    while True:
        answer = input_fn("Tout est bon, le bot peut postuler et envoyer ? [o]ui / [n]on (offre suivante) / [q]uitter : ").strip().lower()
        if answer in ("o", "oui", "y", "yes"):
            decision = YES
            break
        if answer in ("n", "non", "no"):
            decision = NO
            break
        if answer in ("q", "quit", "quitter"):
            decision = QUIT
            break
        print("Réponse non reconnue : tape o, n ou q.")

    for tab in tabs:
        try:
            if tab is not None:
                tab.close()  # type: ignore[attr-defined]
        except Exception:
            pass
    return decision
