"""HTML -> PDF A4 d'UNE seule page, via Chromium headless (Playwright).

Le moteur règle lui-même la mise en page pour que le contenu tienne sur une page :

* il cherche la plus grande taille de police (`--fs`) qui tient dans la page ;
* si la police atteint son maximum et qu'il reste de la place, il augmente les espaces
  entre sections (`--gap`) pour que la page soit bien remplie, pas à moitié vide ;
* si le contenu ne tient pas même à la police minimale, il lève une `DocumentError`
  (le CV maître est alors trop long, ou la lettre trop bavarde) ;
* enfin, `pypdf` confirme que le fichier produit fait bien 1 page.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from playwright.sync_api import Browser, Playwright, sync_playwright
from pypdf import PdfReader

# Hauteur utile d'une page A4 à 96 dpi (1122,5 px) moins une marge de sécurité.
PAGE_LIMIT_PX = 1118


class DocumentError(RuntimeError):
    """Le document ne peut pas être produit en une page A4 propre."""


def count_pages(path: Path) -> int:
    return len(PdfReader(str(path)).pages)


def _largest_fitting(fits: Callable[[float], bool], low: float, high: float, steps: int = 12) -> float | None:
    """Plus grande valeur dans [low, high] pour laquelle `fits` est vrai (recherche dichotomique)."""
    if fits(high):
        return high
    if not fits(low):
        return None
    for _ in range(steps):
        mid = (low + high) / 2
        if fits(mid):
            low = mid
        else:
            high = mid
    return low


class PdfRenderer:
    """À utiliser avec `with` : un seul Chromium pour tous les PDF d'une série."""

    def __init__(self, playwright: Playwright | None = None):
        self._external = playwright
        self._pw: Playwright | None = None
        self._browser: Browser | None = None

    def __enter__(self) -> "PdfRenderer":
        self._pw = self._external or sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        return self

    def __exit__(self, *exc) -> None:
        if self._browser:
            self._browser.close()
        if self._pw and not self._external:
            self._pw.stop()

    def render(self, html: str, out_path: Path, *, fs_range: tuple[float, float] = (7.5, 10.8),
               fill_page: bool = True) -> dict[str, float]:
        """Écrit le PDF et retourne les réglages retenus ({'font_pt': ..., 'gap': ..., 'height_px': ...})."""
        assert self._browser is not None, "PdfRenderer doit être utilisé avec « with »"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        page = self._browser.new_page(viewport={"width": 794, "height": 1123})
        try:
            page.emulate_media(media="print")
            page.set_content(html, wait_until="load")

            def height_for(font_pt: float, gap: float) -> float:
                return page.evaluate(
                    """([fs, gap]) => {
                        const root = document.documentElement.style;
                        root.setProperty('--fs', fs + 'pt');
                        root.setProperty('--gap', String(gap));
                        return document.querySelector('.page').offsetHeight;
                    }""",
                    [font_pt, gap],
                )

            font = _largest_fitting(lambda f: height_for(f, 1.0) <= PAGE_LIMIT_PX, *fs_range)
            if font is None:
                raise DocumentError(
                    f"Le contenu ne tient pas sur une page A4, même en police {fs_range[0]} pt. "
                    "Raccourcis le CV maître (ou le texte généré)."
                )
            gap = 1.0
            if fill_page and font >= fs_range[1] - 1e-6:
                gap = _largest_fitting(lambda g: height_for(font, g) <= PAGE_LIMIT_PX, 1.0, 2.4) or 1.0
            height = height_for(font, gap)

            page.evaluate("document.querySelector('.page').classList.add('fixed')")
            page.pdf(path=str(out_path), format="A4", print_background=True, prefer_css_page_size=True,
                     margin={"top": "0", "right": "0", "bottom": "0", "left": "0"})
        finally:
            page.close()

        pages = count_pages(out_path)
        if pages != 1:
            out_path.unlink(missing_ok=True)
            raise DocumentError(f"Le PDF généré fait {pages} pages au lieu d'une seule.")
        return {"font_pt": round(font, 2), "gap": round(gap, 2), "height_px": round(height)}
