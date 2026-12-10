"""Sources par API officielle : France Travail et La bonne alternance (réponses HTTP simulées)."""

import pytest

from jobbot.scraping import SCRAPERS, build_scrapers
from jobbot.scraping.francetravail import FranceTravailScraper
from jobbot.scraping.labonnealternance import LaBonneAlternanceScraper
from jobbot.settings import ConfigError


class FakeResponse:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeHttp:
    def __init__(self, gets, post=None):
        self.gets = list(gets)
        self.post_response = post
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(("GET", url, kw))
        return self.gets.pop(0)

    def post(self, url, **kw):
        self.calls.append(("POST", url, kw))
        return self.post_response


FT_OFFER = {
    "id": "190ABCD",
    "intitule": "Développeur web full stack en alternance (H/F)",
    "description": "Rythme : 2 semaines en entreprise / 1 semaine à l'école.",
    "dateCreation": "2026-12-09T10:00:00.000Z",
    "lieuTravail": {"libelle": "75 - Paris 11e"},
    "entreprise": {"nom": "GLOBEX"},
    "typeContratLibelle": "Contrat à durée déterminée - 24 Mois",
    "natureContrat": "Contrat apprentissage",
    "alternance": True,
    "contact": {"urlPostulation": "https://globex.fr/postuler"},
}


@pytest.fixture
def ft_env(monkeypatch):
    monkeypatch.setenv("FRANCE_TRAVAIL_CLIENT_ID", "id")
    monkeypatch.setenv("FRANCE_TRAVAIL_CLIENT_SECRET", "secret")


def test_sources_enregistrees_et_wttj_retire():
    assert {"francetravail", "labonnealternance", "linkedin", "hellowork"} <= set(SCRAPERS)
    assert "wttj" not in SCRAPERS


def test_france_travail_token_puis_recherche(ft_env):
    http = FakeHttp([FakeResponse(206, {"resultats": [FT_OFFER, {**FT_OFFER, "id": "X2", "alternance": False}]})],
                    post=FakeResponse(200, {"access_token": "tok", "expires_in": 1499}))
    scraper = FranceTravailScraper({"keywords": ["developpeur web"]}, http=http)
    offers = list(scraper.search([], [], 10, lambda url: False))
    method, url, kw = http.calls[0]
    assert method == "POST" and url.startswith("https://entreprise.francetravail.fr/connexion/oauth2/access_token")
    assert kw["params"] == {"realm": "/partenaire"}
    assert kw["data"]["grant_type"] == "client_credentials" and "api_offresdemploiv2" in kw["data"]["scope"]
    _, url, kw = http.calls[1]
    assert url == "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
    assert kw["headers"]["Authorization"] == "Bearer tok"
    assert kw["params"]["motsCles"] == "developpeur web" and kw["params"]["region"] == "11"
    assert len(offers) == 1                                  # l'offre hors alternance est ignorée
    o = offers[0]
    assert o.source == "francetravail" and o.company == "GLOBEX" and o.location == "75 - Paris 11e"
    assert o.url == "https://candidat.francetravail.fr/offres/recherche/detail/190ABCD"
    assert o.apply_url == "https://globex.fr/postuler"
    assert "apprentissage" in o.contract.lower() and o.posted_at == "2026-12-09"


def test_france_travail_aucun_resultat_et_offres_connues(ft_env):
    http = FakeHttp([FakeResponse(204), FakeResponse(200, {"resultats": [FT_OFFER]})],
                    post=FakeResponse(200, {"access_token": "tok"}))
    scraper = FranceTravailScraper({"keywords": ["a", "b"]}, http=http)
    assert list(scraper.search([], [], 10, lambda url: True)) == []


def test_france_travail_sans_identifiants(monkeypatch):
    monkeypatch.delenv("FRANCE_TRAVAIL_CLIENT_ID", raising=False)
    monkeypatch.delenv("FRANCE_TRAVAIL_CLIENT_SECRET", raising=False)
    with pytest.raises(ConfigError, match="francetravail.io"):
        list(FranceTravailScraper({}, http=FakeHttp([])).search([], [], 10, lambda url: False))


LBA_JOB = {
    "identifier": {"id": "abc123", "partner_job_id": "abc123", "partner_label": "La bonne alternance"},
    "workplace": {"name": "Initech", "legal_name": "INITECH SAS", "brand": None,
                  "location": {"address": "20 AVENUE DE SEGUR 75007 PARIS"}},
    "apply": {"url": "https://labonnealternance.apprentissage.beta.gouv.fr/offre/abc123"},
    "contract": {"start": "2027-09-01T00:00:00.000Z", "duration": 12, "type": ["Apprentissage"]},
    "offer": {"title": "Développeur web PHP", "description": "Vous développerez notre site.",
              "desired_skills": ["Rigueur"], "publication": {"creation": "2026-12-08T09:00:00.000Z"}},
}


def test_la_bonne_alternance_recherche(monkeypatch):
    monkeypatch.setenv("LBA_API_KEY", "cle")
    http = FakeHttp([FakeResponse(200, {"jobs": [LBA_JOB], "recruiters": [{"x": 1}], "warnings": []})])
    scraper = LaBonneAlternanceScraper({"departements": ["75", "92"]}, http=http)
    offers = list(scraper.search([], [], 10, lambda url: False))
    _, url, kw = http.calls[0]
    assert url == "https://api.apprentissage.beta.gouv.fr/api/job/v1/search"
    assert kw["headers"]["Authorization"] == "Bearer cle"
    assert ("romes", "M1805") in kw["params"] and ("departements", "92") in kw["params"]
    assert len(offers) == 1
    o = offers[0]
    assert o.source == "labonnealternance" and o.company == "Initech" and "75007 PARIS" in o.location
    assert o.url == "https://labonnealternance.apprentissage.beta.gouv.fr/offre/abc123"
    assert o.contract == "Alternance (Apprentissage)" and o.posted_at == "2026-12-08"
    assert "Début du contrat : 01/09/2027" in o.description and "12 mois" in o.description


def test_la_bonne_alternance_sans_cle(monkeypatch):
    monkeypatch.delenv("LBA_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="api.apprentissage.beta.gouv.fr"):
        list(LaBonneAlternanceScraper({}, http=FakeHttp([])).search([], [], 10, lambda url: False))


def test_sources_api_reservees_a_lalternance():
    scrapers = build_scrapers(["francetravail", "labonnealternance", "linkedin"], {})
    assert [s.name for s in scrapers if s.supports("stage")] == ["linkedin"]
    assert all(s.supports("alternance") for s in scrapers)


def test_offres_api_acceptees_par_les_filtres_alternance():
    from jobbot.filtering import FilterConfig, evaluate
    from jobbot.scraping import francetravail, labonnealternance
    cfg = FilterConfig.from_dict({"earliest_start": "2027-06-01", "accepted_rhythms": ["2s/1s"]}, kind="alternance")
    for offer in (francetravail.to_offer(FT_OFFER), labonnealternance.to_offer(LBA_JOB)):
        verdict = evaluate(offer, cfg)
        assert verdict.accepted, (offer.source, verdict.reason)
