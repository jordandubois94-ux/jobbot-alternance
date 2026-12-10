"""Piste STAGE : configuration, mémoire par piste, recherche, documents et formulaires."""

from dataclasses import replace
from datetime import date

import pytest

from jobbot import pipeline
from jobbot.documents import cover_letter
from jobbot.models import JobOffer
from jobbot.scraping.linkedin import LinkedInScraper
from jobbot.settings import ConfigError
from jobbot.storage import OfferStore
from jobbot.tracks import load_tracks

CONFIG = """
sources: [fake]
queries: ["alternance dev"]
locations: ["Paris"]
max_results_per_source: 10
sites:
  wttj: {search_url: "https://wttj/alt?q={query}"}
filters:
  earliest_start: "2027-06-01"
  accepted_rhythms: ["2s/1s"]
  strict_web: true
stage:
  enabled: true
  queries: ["stage dev"]
  sites:
    wttj: {search_url: "https://wttj/stage?q={query}"}
    linkedin: {job_type: "I"}
  filters:
    available_from: "2027-04-28"
    available_until: "2027-06-18"
    max_duration_months: 3
"""


# --- Configuration des pistes ---------------------------------------------------
def test_pistes_chargees_avec_heritage():
    import yaml
    alt, stage = load_tracks(yaml.safe_load(CONFIG))
    assert (alt.kind, stage.kind) == ("alternance", "stage")
    assert stage.queries == ["stage dev"] and stage.locations == ["Paris"] and stage.max_results == 10
    assert stage.sites["wttj"]["search_url"].startswith("https://wttj/stage")
    assert alt.sites["wttj"]["search_url"].startswith("https://wttj/alt")
    assert stage.sites["linkedin"] == {"job_type": "I"}
    assert stage.filters.kind == "stage" and stage.filters.strict_web            # hérité
    assert stage.filters.available_until == date(2027, 6, 18)


def test_piste_unique_et_piste_inconnue():
    import yaml
    config = yaml.safe_load(CONFIG)
    assert [t.kind for t in load_tracks(config, ["stage"])] == ["stage"]
    with pytest.raises(ConfigError):
        load_tracks(config, ["cdi"])
    config["stage"]["enabled"] = False
    with pytest.raises(ConfigError):
        load_tracks(config, ["stage"])


def test_ancienne_config_sans_section_stage():
    tracks = load_tracks({"queries": ["q"], "locations": ["Paris"]})
    assert [t.kind for t in tracks] == ["alternance"]


# --- Mémoire par piste ----------------------------------------------------------
def test_offre_rejetee_en_alternance_reexaminee_par_la_piste_stage():
    store = OfferStore(":memory:")
    offer = JobOffer(url="https://x.com/jobs/1", title="Stage dev web", company="A")
    store.save(offer, "rejected", "stage (pas une alternance)")
    assert store.is_known(offer.key, "alternance")
    assert not store.is_known(offer.key, "stage")
    offer.kind = "stage"
    store.save(offer, "kept", "")
    assert store.is_known(offer.key, "stage")


def test_offre_retenue_jamais_reexaminee_par_une_autre_piste():
    store = OfferStore(":memory:")
    offer = JobOffer(url="https://x.com/jobs/2", title="Alternance dev web", company="A")
    store.save(offer, "kept", "")
    assert store.is_known(offer.key, "stage")


def test_base_existante_migree(tmp_path):
    path = tmp_path / "db.sqlite"
    store = OfferStore(path)
    store.save(JobOffer(url="https://x.com/jobs/3", title="t", company="c"), "rejected", "r")
    store._db.execute("DELETE FROM seen")       # simule une base d'avant les pistes
    store._db.commit()
    store.close()
    store = OfferStore(path)
    assert store.is_known("x.com/jobs/3", "alternance") and not store.is_known("x.com/jobs/3", "stage")


# --- Recherche de bout en bout -----------------------------------------------------
def _offers():
    return [
        JobOffer(url="https://fake.com/jobs/1", source="fake", title="Alternance Développeur Web Full-Stack",
                 company="Globex", location="Paris (75)", contract="Alternance",
                 description="Rythme : 2 semaines en entreprise / 1 semaine en cours. Début : septembre 2027."),
        JobOffer(url="https://fake.com/jobs/2", source="fake", title="Stage Développeur Web", company="Initech",
                 location="Paris", contract="Stage", description="Stage de 2 mois, début mai 2027."),
        JobOffer(url="https://fake.com/jobs/3", source="fake", title="Stage Développeur Web", company="Hooli",
                 location="Paris", contract="Stage", description="Stage de 6 mois."),
    ]


class FakeScraper:
    name = "fake"

    def __init__(self, cfg):
        self.cfg = cfg

    def search(self, queries, locations, max_results, is_known):
        for offer in _offers():
            if not is_known(offer.url):
                yield offer


@pytest.fixture
def env(settings, tmp_path, monkeypatch):
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "search.yaml").write_text(CONFIG, encoding="utf-8")
    s = replace(settings, search_config_path=tmp_path / "config" / "search.yaml", llm_api_key="")
    seen_configs = []

    def fake_build(names, cfg, headless=True):
        seen_configs.append(cfg)
        return [FakeScraper(cfg)]

    monkeypatch.setattr(pipeline, "build_scrapers", fake_build)
    return s, OfferStore(":memory:"), seen_configs


def test_recherche_alternance_puis_stage(env):
    settings, store, seen_configs = env
    report = pipeline.run_search(settings, store, say=lambda _: None)
    # l'alternance lit 3 offres ; le stage relit les 2 stages rejetés par l'alternance
    assert report.scanned_by_kind == {"alternance": 3, "stage": 2}
    assert report.kept_by_kind == {"alternance": 1, "stage": 1}
    kept_stage = store.get("fake.com/jobs/2")
    assert kept_stage.status == "kept" and kept_stage.offer.kind == "stage"
    assert kept_stage.offer.duration == "2 mois" and kept_stage.offer.start_date == "2027-05-01"
    assert "trop long" in store.get("fake.com/jobs/3").reason
    assert seen_configs[1]["sites"]["wttj"]["search_url"].startswith("https://wttj/stage")
    # second passage : rien n'est relu
    again = pipeline.run_search(settings, store, say=lambda _: None)
    assert again.scanned == 0


def test_recherche_piste_stage_seule(env):
    settings, store, _ = env
    report = pipeline.run_search(settings, store, tracks=["stage"], say=lambda _: None)
    assert set(report.scanned_by_kind) == {"stage"}


# --- Scraping LinkedIn : filtre « Stage » ---------------------------------------------
def test_linkedin_filtre_type_emploi(monkeypatch):
    captured = {}

    class Resp:
        status_code = 200
        text = ""

    class Session:
        headers = {}

        def get(self, url, params=None, timeout=0):
            captured.update(params or {})
            return Resp()

    scraper = LinkedInScraper({"job_type": "I", "pages": 1})
    monkeypatch.setattr(scraper, "_session", lambda: Session())
    list(scraper.search(["stage dev"], ["Paris"], 5, lambda url: False))
    assert captured["f_JT"] == "I"


# --- Profil et lettre -------------------------------------------------
def test_profil_vue_stage(profile):
    stage = profile.for_kind("stage")
    assert stage.start_iso == "2027-04-28" and stage.end_iso == "2027-06-18"
    assert "28 avril 2027" in stage.search_goal and "18 juin 2027" in stage.search_goal
    assert stage.contract_label == "stage"
    assert profile.for_kind("alternance") is profile and profile.end_iso == ""
    assert "alternance" in profile.search_goal


def test_profil_internship_role_surcharge(profile):
    raw = dict(profile.raw, internship_role={"start_date": "2027-05-02", "end_date": "2027-06-30"})
    stage = type(profile)(raw).for_kind("stage")
    assert stage.start_iso == "2027-05-02" and "30 juin 2027" in stage.search_goal


def test_lettre_de_stage_objet_et_modele(tmp_path, profile):
    offer = JobOffer(url="https://x.com/1", title="Développeur Web (H/F)", company="Globex", kind="stage")
    html = cover_letter.render_letter_html(offer, profile.for_kind("stage"), ["a", "b", "c"])
    assert "candidature pour un stage" in html
    alt = cover_letter.template_for(tmp_path / "lettre_modele.txt", "alternance")
    (tmp_path / "lettre_modele_stage.txt").write_text("x", encoding="utf-8")
    assert cover_letter.template_for(tmp_path / "lettre_modele.txt", "stage").name == "lettre_modele_stage.txt"
    assert alt.name == "lettre_modele.txt"


def test_modele_de_lettre_stage_du_projet_respecte_les_regles(profile):
    from pathlib import Path
    from jobbot.settings import ROOT
    offer = JobOffer(url="https://x.com/1", title="Stage Développeur Web", company="Globex", kind="stage")
    paragraphs = cover_letter.fallback_paragraphs(Path(ROOT) / "config" / "lettre_modele_stage.txt", offer)
    assert len(paragraphs) == 3 and "Globex" in " ".join(paragraphs)
    assert "2027" in paragraphs[0] and "alternance" not in " ".join(paragraphs).lower()
