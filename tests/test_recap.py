"""Tests de la page récap du jour (outputs/AAAA-MM-JJ/recap.html)."""

import json
from datetime import date
from pathlib import Path

from jobbot.documents.bundle import load_bundle
from jobbot.documents.recap import recap_for_day, write_recap
from jobbot.models import JobOffer
from jobbot.storage import OfferStore


def make_folder(day: Path, name: str, offer: JobOffer, letter: str = "Madame, Monsieur,\n\nBonjour.") -> Path:
    folder = day / name
    folder.mkdir(parents=True)
    (folder / "offre.json").write_text(json.dumps(offer.to_dict(), ensure_ascii=False), encoding="utf-8")
    (folder / "Lettre_Motivation_Doe_Jane.pdf").write_bytes(b"%PDF-1.4")
    (folder / "Lettre_Motivation_Doe_Jane.txt").write_text(letter, encoding="utf-8")
    return folder


def offer(n: int, **kw) -> JobOffer:
    base = dict(url=f"https://x.com/{n}", title=f"Dev web {n}", company=f"Société {n}", location="Paris")
    return JobOffer(**{**base, **kw})


def test_recap_contient_une_carte_par_offre(tmp_path: Path):
    day = tmp_path / "2026-12-10"
    a = load_bundle(make_folder(day, "01_a", offer(1, apply_url="https://ats.com/apply/1")))
    b = load_bundle(make_folder(day, "02_b", offer(2, flags=["début non précisé"])))
    html = write_recap(day, [(a, "ready"), (b, "ready")]).read_text(encoding="utf-8")
    assert html.count('class="card') == 2
    assert 'href="https://ats.com/apply/1"' in html and 'href="https://x.com/2"' in html
    assert 'href="01_a/Lettre_Motivation_Doe_Jane.pdf"' in html
    assert "début non précisé" in html and "Bonjour." in html
    assert "2 offres" in html


def test_recap_echappe_le_html(tmp_path: Path):
    day = tmp_path / "2026-12-10"
    b = load_bundle(make_folder(day, "01_a", offer(1, company="A<b>&Co"), letter="<script>x</script>"))
    html = write_recap(day, [(b, "ready")]).read_text(encoding="utf-8")
    assert "A&lt;b&gt;&amp;Co" in html and "<b>&Co" not in html
    assert "<script>x</script>" not in html


def test_recap_marque_les_offres_envoyees(tmp_path: Path):
    day = tmp_path / "2026-12-10"
    b = load_bundle(make_folder(day, "01_a", offer(1)))
    html = write_recap(day, [(b, "sent")]).read_text(encoding="utf-8")
    assert "Envoyée" in html


def test_recap_du_jour_depuis_la_base(settings, tmp_path: Path):
    from dataclasses import replace
    s = replace(settings, outputs_dir=tmp_path / "out")
    store = OfferStore(":memory:")
    today = s.outputs_dir / "2026-12-10"
    yesterday = s.outputs_dir / "2026-12-09"
    for n, (day, status) in enumerate([(today, "ready"), (today, "sent"), (yesterday, "ready")], start=1):
        o = offer(n)
        folder = make_folder(day, f"{n:02d}_x", o)
        store.save(o, status, folder=str(folder))
    path = recap_for_day(s, store, date(2026, 12, 10))
    html = path.read_text(encoding="utf-8")
    assert path == today / "recap.html"
    assert html.count('class="card') == 2 and "Société 3" not in html
    assert recap_for_day(s, store, date(2026, 12, 11)) is None
