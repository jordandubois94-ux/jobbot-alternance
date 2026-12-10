"""Tests du stockage SQLite et des parseurs HTML (sur des fragments représentatifs)."""

import pytest

from jobbot.models import JobOffer
from jobbot.scraping.common import html_to_text, parse_generic_page, parse_jsonld_job
from jobbot.scraping.linkedin import extract_external_apply_url, parse_detail, parse_search_cards
from jobbot.storage import STATUSES, OfferStore


def make_offer(url="https://www.linkedin.com/jobs/view/3912345678", **kw):
    return JobOffer(url=url, title=kw.pop("title", "Dev web"), company=kw.pop("company", "Acme"), **kw)


# --- Stockage ----------------------------------------------------------------------
def test_sauvegarde_lecture_et_mise_a_jour():
    store = OfferStore(":memory:")
    offer = make_offer()
    assert not store.is_known(offer.key)
    store.save(offer, "kept", "ok")
    assert store.is_known(offer.key) and store.get(offer.key).status == "kept"
    store.update(offer.key, status="ready", folder="/tmp/x")
    stored = store.get(offer.key)
    assert stored.status == "ready" and stored.folder == "/tmp/x" and stored.offer.title == "Dev web"
    assert store.counts() == {"ready": 1}


def test_resauvegarde_conserve_la_premiere_date_et_le_dossier():
    store = OfferStore(":memory:")
    offer = make_offer()
    store.save(offer, "ready", folder="/tmp/x")
    first_seen = store.get(offer.key).first_seen
    store.save(offer, "kept", "réexamen")
    again = store.get(offer.key)
    assert again.first_seen == first_seen and again.folder == "/tmp/x" and again.status == "kept"


def test_doublon_inter_sources():
    store = OfferStore(":memory:")
    store.save(make_offer(), "kept")
    other = make_offer(url="https://www.hellowork.com/fr-fr/emplois/999.html", source="hellowork")
    assert store.is_duplicate(other)
    store2 = OfferStore(":memory:")
    store2.save(make_offer(), "rejected", "stage")
    assert not store2.is_duplicate(other)     # une offre rejetée ne bloque pas une autre publication


def test_statut_invalide():
    with pytest.raises(ValueError):
        OfferStore(":memory:").save(make_offer(), "inconnu")


def test_liste_par_statut():
    store = OfferStore(":memory:")
    store.save(make_offer("https://a.com/1", title="A"), "kept")
    store.save(make_offer("https://a.com/2", title="B"), "sent")
    assert [s.offer.title for s in store.list("kept")] == ["A"]
    assert len(store.list()) == 2


def test_statuts_valides():
    assert STATUSES == ("rejected", "kept", "ready", "sent", "failed")


@pytest.mark.parametrize("old, new", [("applied", "sent"), ("generated", "ready"), ("skipped", "ready")])
def test_migration_des_anciens_statuts(tmp_path, old, new):
    db = tmp_path / "j.db"
    store = OfferStore(db)
    offer = make_offer()
    store.save(offer, "kept")
    store._db.execute("UPDATE offers SET status = ?", (old,))
    store._db.commit()
    store.close()
    migrated = OfferStore(db)
    assert migrated.get(offer.key).status == new
    migrated.close()


# --- Parseurs -------------------------------------------------------------------------
LINKEDIN_SEARCH = """
<li><div class="base-card"><a class="base-card__full-link" href="https://fr.linkedin.com/jobs/view/dev-web-alternance-at-acme-3912345678?trk=x"></a>
<h3 class="base-search-card__title"> Développeur Web - Alternance </h3>
<h4 class="base-search-card__subtitle"><a>Acme</a></h4>
<span class="job-search-card__location">Paris, Île-de-France, France</span>
<time datetime="2026-11-20">il y a 1 semaine</time></div></li>
<li><div><span>carte sans lien</span></div></li>
"""

LINKEDIN_DETAIL = """
<html><body><h2 class="top-card-layout__title">Développeur Web - Alternance</h2>
<a class="topcard__org-name-link">Acme</a><span class="topcard__flavor--bullet">Paris</span>
<div class="show-more-less-html__markup"><p>Rythme : 2 semaines / 1 semaine.</p><ul><li>PHP</li><li>MySQL</li></ul></div>
<ul><li class="description__job-criteria-item"><h3 class="description__job-criteria-subheader">Type d'emploi</h3>
<span class="description__job-criteria-text">Temps plein</span></li></ul>
<code id="applyUrl"><!--"https://www.linkedin.com/jobs/view/externalApply/3912345678?url=https%3A%2F%2Fcareers.acme.com%2Fjob%2F42&amp;urlHash=zz"--></code>
</body></html>
"""


def test_cartes_de_recherche_linkedin():
    offers = parse_search_cards(LINKEDIN_SEARCH)
    assert len(offers) == 1
    o = offers[0]
    assert o.title == "Développeur Web - Alternance" and o.company == "Acme" and "Île-de-France" in o.location
    assert o.posted_at == "2026-11-20" and "?" not in o.url and o.key == "linkedin:3912345678"


def test_detail_linkedin_et_lien_externe():
    offer = parse_detail(LINKEDIN_DETAIL, JobOffer(url="https://www.linkedin.com/jobs/view/3912345678"))
    assert "Rythme : 2 semaines" in offer.description and "- PHP" in offer.description
    assert offer.contract == "Temps plein" and offer.apply_url == "https://careers.acme.com/job/42"
    assert extract_external_apply_url("<html></html>") == ""


JSONLD_PAGE = """
<html><head><script type="application/ld+json">
{"@context":"https://schema.org","@graph":[{"@type":"Organization","name":"X"},
{"@type":"JobPosting","title":"Développeur Full-Stack (Alternance)","datePosted":"2026-11-25T10:00:00",
 "employmentType":["FULL_TIME"],"hiringOrganization":{"@type":"Organization","name":"Globex"},
 "jobLocation":{"@type":"Place","address":{"addressLocality":"Villejuif","postalCode":"94800","addressCountry":"FR"}},
 "description":"<p>Mission&nbsp;:</p><ul><li>Coder</li><li>Tester</li></ul>"}]}
</script></head><body><h1>Autre titre</h1></body></html>
"""


def test_json_ld_jobposting_dans_un_graph():
    offer = parse_jsonld_job(JSONLD_PAGE, "https://x.fr/job", "wttj")
    assert offer.title == "Développeur Full-Stack (Alternance)" and offer.company == "Globex"
    assert "Villejuif" in offer.location and "94800" in offer.location
    assert offer.posted_at == "2026-11-25" and "- Coder" in offer.description


def test_json_ld_absent_ou_invalide():
    assert parse_jsonld_job("<html></html>", "u", "s") is None
    assert parse_jsonld_job('<script type="application/ld+json">{pas du json</script>', "u", "s") is None


def test_page_generique_et_html_to_text():
    offer = parse_generic_page("<html><body><nav>menu</nav><h1>Super poste</h1><p>Texte</p></body></html>", "u", "web")
    assert offer.title == "Super poste" and "menu" not in offer.description and "Texte" in offer.description
    assert html_to_text("a<br>b") == "a\nb"


def test_source_inconnue_donne_une_erreur_de_configuration():
    from jobbot.scraping import build_scrapers
    from jobbot.settings import ConfigError
    with pytest.raises(ConfigError, match="Source inconnue"):
        build_scrapers(["nimporte"], {})
