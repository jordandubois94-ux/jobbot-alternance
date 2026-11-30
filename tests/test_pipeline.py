"""Test d'intégration : recherche -> filtrage -> mémorisation -> génération, avec un faux scraper."""

from dataclasses import replace

import pytest

from jobbot import pipeline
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
    report = pipeline.run_search(settings, store, use_ai=False, say=lambda _: None)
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
    pipeline.run_search(settings, store, use_ai=False, say=lambda _: None)
    report = pipeline.run_search(settings, store, use_ai=False, say=lambda _: None)
    assert report.scanned == 0                      # tout est déjà en mémoire
    report = pipeline.run_search(settings, store, use_ai=False, recheck=True, say=lambda _: None)
    assert report.scanned == 4                      # --recheck réexamine tout


def test_dry_run_nenregistre_rien(env):
    settings, store = env
    pipeline.run_search(settings, store, use_ai=False, dry_run=True, say=lambda _: None)
    assert store.list() == []


def test_generation_des_documents_pour_les_offres_retenues(env, profile, master_md):
    settings, store = env
    settings.resume_master_path.write_text(master_md, encoding="utf-8")
    pipeline.run_search(settings, store, use_ai=False, say=lambda _: None)
    bundles = pipeline.run_generate(settings, store, profile, use_ai=False, say=lambda _: None)
    assert len(bundles) == 1
    folder = bundles[0].folder
    assert (folder / "CV_Doe_Jane.pdf").exists() and (folder / "Lettre_Motivation_Doe_Jane.pdf").exists()
    assert (folder / "infos_offre.txt").exists() and (folder / "offre.json").exists()
    stored = store.get("fake.com/jobs/1")
    assert stored.status == "generated" and stored.folder == str(folder)
    assert pipeline.run_generate(settings, store, profile, use_ai=False, say=lambda _: None) == []   # rien en attente


def test_cv_maitre_manquant_donne_un_message_clair(env, profile):
    """Sans sections de CV dans profile.yaml ET sans resume_master.md : message clair."""
    settings, store = env
    pipeline.run_search(settings, store, use_ai=False, say=lambda _: None)
    from jobbot.profile import Profile
    from jobbot.settings import ConfigError
    bare = Profile({"personal": profile.raw["personal"]})
    with pytest.raises(ConfigError, match="CV maître introuvable"):
        pipeline.run_generate(settings, store, bare, use_ai=False, say=lambda _: None)


def test_resolve_folder_par_prefixe(env):
    settings, _ = env
    (settings.outputs_dir / "03_Finastra_Dev").mkdir(parents=True)
    assert pipeline.resolve_folder(settings, "03").name == "03_Finastra_Dev"
    with pytest.raises(FileNotFoundError):
        pipeline.resolve_folder(settings, "99")
