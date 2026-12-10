"""Test d'intégration : recherche -> filtrage -> mémorisation -> lettres, avec un faux scraper."""

from dataclasses import replace
from datetime import date

import pytest

from jobbot import pipeline
from jobbot.documents.pdf import DocumentError
from jobbot.models import JobOffer
from jobbot.storage import OfferStore

CONFIG = """
sources: [fake]
queries: ["alternance dev"]
locations: ["Paris"]
max_results_per_source: 10
filters:
  earliest_start: "2027-06-01"
  accepted_rhythms: ["2s/1s"]
"""


def offers():
    return [
        JobOffer(url="https://fake.com/jobs/1", source="fake", title="Alternance Développeur Web Full-Stack",
                 company="Globex", location="Paris (75)", contract="Alternance",
                 description="Rythme : 2 semaines en entreprise / 1 semaine en cours. Début : septembre 2027. Stack : React et Docker."),
        JobOffer(url="https://fake.com/jobs/2", source="fake", title="Stage Développeur Web", company="Initech",
                 location="Paris", contract="Stage", description="Stage de 6 mois."),
        JobOffer(url="https://fake.com/jobs/3", source="fake", title="Alternance Développeur Web", company="Hooli",
                 location="Paris", contract="Alternance", description="Rythme : 3j/2j."),
        JobOffer(url="https://other.com/jobs/9", source="fake", title="Alternance Développeur Web Full-Stack",
                 company="Globex", location="Paris (75)", contract="Alternance",
                 description="Même offre publiée sur un autre site. Rythme : 2 semaines en entreprise / 1 semaine en cours."),
    ]


class FakeScraper:
    name = "fake"

    def __init__(self, *a, **k):
        self.calls = 0

    def search(self, queries, locations, max_results, is_known):
        self.calls += 1
        for offer in offers():
            if not is_known(offer.url):
                yield offer


@pytest.fixture
def env(settings, tmp_path, monkeypatch):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "search.yaml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "config" / "lettre_modele.txt").write_text(
        "Je veux rejoindre {company}.\n\nMon stage en PHP et MySQL.\n\nMerci pour {title}.", encoding="utf-8")
    (tmp_path / "resumes").mkdir(exist_ok=True)
    s = replace(
        settings, search_config_path=tmp_path / "config" / "search.yaml",
        letter_template_path=tmp_path / "config" / "lettre_modele.txt",
        resume_master_path=tmp_path / "resumes" / "resume_master.md",
        outputs_dir=tmp_path / "out", llm_api_key="",
    )
    monkeypatch.setattr(pipeline, "build_scrapers", lambda names, cfg, headless=True: [FakeScraper()])
    return s, OfferStore(":memory:")


def test_recherche_filtre_et_memorise(env):
    settings, store = env
    report = pipeline.run_search(settings, store, say=lambda _: None)
    assert report.scanned == 4 and len(report.kept) == 1
    assert report.reasons["stage"] == 1 and report.reasons["rythme incompatible"] == 1
    assert report.reasons["doublon"] == 1
    assert store.get("fake.com/jobs/1").status == "kept"
    assert store.get("fake.com/jobs/2").status == "rejected"
    assert store.get("other.com/jobs/9").status == "rejected"       # doublon de la 1re offre
    kept = store.get("fake.com/jobs/1").offer
    assert kept.rhythm and kept.start_date == "2027-09-01"


def test_deuxieme_passage_ne_relit_pas_les_offres_connues(env):
    settings, store = env
    pipeline.run_search(settings, store, say=lambda _: None)
    report = pipeline.run_search(settings, store, say=lambda _: None)
    assert report.scanned == 0                      # tout est déjà en mémoire
    report = pipeline.run_search(settings, store, recheck=True, say=lambda _: None)
    assert report.scanned == 4                      # --recheck réexamine tout


def test_dry_run_nenregistre_rien(env):
    settings, store = env
    pipeline.run_search(settings, store, dry_run=True, say=lambda _: None)
    assert store.list() == []


def test_lettres_pour_les_offres_retenues(env, profile, master_md):
    settings, store = env
    settings.resume_master_path.write_text(master_md, encoding="utf-8")
    pipeline.run_search(settings, store, say=lambda _: None)
    bundles = pipeline.run_letters(settings, store, profile, use_ai=False, today=date(2026, 12, 10), say=lambda _: None)
    assert len(bundles) == 1
    folder = bundles[0].folder
    assert folder.parent.name == "2026-12-10"
    assert (folder / "Lettre_Motivation_Doe_Jane.pdf").exists() and (folder / "Lettre_Motivation_Doe_Jane.txt").exists()
    assert not list(folder.glob("CV_*"))
    stored = store.get("fake.com/jobs/1")
    assert stored.status == "ready" and stored.folder == str(folder)
    assert pipeline.run_letters(settings, store, profile, use_ai=False, say=lambda _: None) == []   # rien en attente


def test_echec_dune_lettre_passe_en_failed_et_continue(env, profile, master_md, monkeypatch):
    settings, store = env
    settings.resume_master_path.write_text(master_md, encoding="utf-8")
    store.save(JobOffer(url="https://a.com/1", title="Dev web", company="A"), "kept")
    store.save(JobOffer(url="https://b.com/2", title="Dev web", company="B"), "kept")
    real = pipeline.generate_bundle

    def flaky(offer, **kw):
        if offer.company == "A":
            raise DocumentError("trop long")
        return real(offer, **kw)

    monkeypatch.setattr(pipeline, "generate_bundle", flaky)
    bundles = pipeline.run_letters(settings, store, profile, use_ai=False, today=date(2026, 12, 10), say=lambda _: None)
    assert [b.offer.company for b in bundles] == ["B"]
    assert store.get("a.com/1").status == "failed" and store.get("b.com/2").status == "ready"


def test_cv_maitre_manquant_donne_un_message_clair(env, profile):
    """Sans sections de CV dans profile.yaml ET sans resume_master.md : message clair."""
    settings, store = env
    pipeline.run_search(settings, store, say=lambda _: None)
    from jobbot.profile import Profile
    from jobbot.settings import ConfigError
    bare = Profile({"personal": profile.raw["personal"]})
    with pytest.raises(ConfigError, match="CV maître introuvable"):
        pipeline.run_letters(settings, store, bare, use_ai=False, say=lambda _: None)


def test_erreur_inattendue_et_nouvel_essai_au_lancement_suivant(env, profile, master_md, monkeypatch):
    settings, store = env
    settings.resume_master_path.write_text(master_md, encoding="utf-8")
    store.save(JobOffer(url="https://a.com/1", title="Dev web", company="A"), "kept")
    store.save(JobOffer(url="https://b.com/2", title="Dev web", company="B"), "kept")
    real = pipeline.generate_bundle

    def flaky(offer, **kw):
        if offer.company == "A":
            raise RuntimeError("Chromium a planté")       # erreur hors DocumentError/OSError
        return real(offer, **kw)

    monkeypatch.setattr(pipeline, "generate_bundle", flaky)
    run = lambda: pipeline.run_letters(settings, store, profile, use_ai=False, today=date(2026, 12, 10),
                                       say=lambda _: None)
    assert [b.offer.company for b in run()] == ["B"]
    assert store.get("a.com/1").status == "failed"
    monkeypatch.setattr(pipeline, "generate_bundle", real)
    assert [b.offer.company for b in run()] == ["A"]      # l'offre en échec est retentée
    assert store.get("a.com/1").status == "ready"


def test_source_sans_cle_ignoree_sans_erreur(env, monkeypatch):
    from jobbot.settings import ConfigError
    settings, store = env

    class NoKey(FakeScraper):
        name = "francetravail"

        def search(self, *a, **k):
            raise ConfigError("FRANCE_TRAVAIL_CLIENT_ID absent du fichier .env.")
            yield  # pragma: no cover

    monkeypatch.setattr(pipeline, "build_scrapers", lambda names, cfg, headless=True: [NoKey(), FakeScraper()])
    lines = []
    report = pipeline.run_search(settings, store, say=lines.append)
    assert report.errors == [] and report.scanned == 4
    assert any("ignorée" in line and "FRANCE_TRAVAIL_CLIENT_ID" in line for line in lines)
