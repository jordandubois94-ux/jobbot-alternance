"""Tests des règles de filtrage : chaque règle du cahier des charges est couverte."""

from datetime import date

import pytest

from jobbot.filtering.rules import (
    FilterConfig, Rhythm, evaluate, find_rhythms, find_start_dates, parse_rhythm_spec, required_levels,
)
from jobbot.models import JobOffer
from jobbot.textutils import canonical_key, norm


def offer(**kw) -> JobOffer:
    base = dict(
        url="https://example.com/job/1", title="Développeur Web Full-Stack - Alternance",
        company="Acme Software", location="Paris, Île-de-France, France",
        contract="Alternance", description="Rejoignez notre équipe produit.",
    )
    base.update(kw)
    return JobOffer(**base)


def test_offre_valide_est_acceptee_avec_avertissements():
    v = evaluate(offer())
    assert v.accepted
    assert any("rythme" in f for f in v.flags)
    assert any("date de début" in f for f in v.flags)


# --- Contrat -----------------------------------------------------------------
@pytest.mark.parametrize("title,contract,expected", [
    ("Stage développeur web 6 mois", "Stage", "stage"),
    ("Développeur web H/F", "CDI", "CDI"),
    ("Développeur PHP", "CDD", "CDD"),
    ("Développeur web freelance", "", "CDD"),
    ("Développeur web", "", "contrat non identifié"),
])
def test_contrats_refuses(title, contract, expected):
    v = evaluate(offer(title=title, contract=contract, description="Mission de développement."))
    assert not v.accepted and expected in v.reason


def test_stage_ou_alternance_dans_le_titre_est_accepte():
    assert evaluate(offer(title="Développeur web - Stage ou alternance", contract="")).accepted


def test_apprentissage_automatique_nest_pas_une_alternance():
    v = evaluate(offer(title="Développeur web", contract="",
                       description="Notions d'apprentissage automatique appréciées."))
    assert not v.accepted


def test_pas_dalternance_nest_pas_une_alternance():
    v = evaluate(offer(title="Développeur web", contract="", description="Poste sans alternance possible."))
    assert not v.accepted


def test_alternance_seulement_dans_la_description_est_acceptee_avec_flag():
    v = evaluate(offer(title="Développeur web", contract="Temps plein",
                       description="Nous recrutons un développeur en alternance pour 2 ans."))
    assert v.accepted and any("description" in f for f in v.flags)


# --- Écoles / CFA ------------------------------------------------------------
@pytest.mark.parametrize("company", ["EFREI Paris", "CFA Informatique", "Digital Campus", "École Supérieure X"])
def test_ecoles_refusees_par_nom(company):
    assert "école" in evaluate(offer(company=company)).reason


def test_annonce_de_formation_refusee():
    v = evaluate(offer(title="Bachelor Développeur Web en alternance"))
    assert not v.accepted and "formation" in v.reason


def test_annonce_ecole_par_le_texte():
    v = evaluate(offer(description="Notre école vous aide à trouver une entreprise d'accueil."))
    assert not v.accepted and "école" in v.reason


def test_entreprise_normale_nest_pas_une_ecole():
    assert evaluate(offer(company="Institut Pasteur")).accepted


# --- Poste -------------------------------------------------------------------
@pytest.mark.parametrize("title", [
    "Alternance - Business Developer", "Alternance Data Scientist", "Alternance DevOps Cloud",
    "Alternance Chef de projet digital", "Alternance Développeur mobile iOS", "Alternance Web Designer",
])
def test_postes_hors_cible(title):
    assert "hors cible" in evaluate(offer(title=title)).reason


def test_web_et_mobile_reste_accepte():
    assert evaluate(offer(title="Alternance Développeur web et mobile")).accepted


def test_developpeur_generique_accepte_avec_flag_ou_refuse_en_mode_strict():
    o = offer(title="Alternance Développeur Java")
    assert evaluate(o).accepted
    assert not evaluate(o, FilterConfig(strict_web=True)).accepted


# --- Lieu --------------------------------------------------------------------
@pytest.mark.parametrize("loc", ["Paris (75)", "Villejuif, Île-de-France", "92100 Boulogne-Billancourt",
                                 "Nanterre", "Greater Paris Metropolitan Region", "Versailles"])
def test_lieux_idf_acceptes(loc):
    assert evaluate(offer(location=loc)).accepted


@pytest.mark.parametrize("loc", ["Lyon, Auvergne-Rhône-Alpes", "Toulouse (31)", "Bordeaux"])
def test_lieux_hors_idf_refuses(loc):
    assert "Île-de-France" in evaluate(offer(location=loc)).reason


def test_france_seule_demande_un_indice_dans_la_description():
    assert not evaluate(offer(location="France")).accepted
    assert evaluate(offer(location="France", description="Poste basé à Paris 13e.")).accepted


# --- Niveau ------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Vous préparez un Bac+3 à Bac+5", {3, 5}),
    ("Niveau Bac +4/5 exigé", {4, 5}),
    ("Master 2 informatique", {5}),
    ("M1 ou M2", {4, 5}),
    ("Bachelor 3 ou Licence", {3}),
    ("Étudiant en 5ème année d'école d'ingénieurs", {5}),
    ("Rejoignez notre scrum master et le webmaster", set()),
])
def test_niveaux_detectes(text, expected):
    assert required_levels(norm(text)) == expected


def test_reserve_bac4_bac5_refuse():
    v = evaluate(offer(description="Profil recherché : Bac+4/5, école d'ingénieurs."))
    assert not v.accepted and "Bac+4" in v.reason


def test_fourchette_incluant_bac3_acceptee():
    assert evaluate(offer(description="Profil : Bac+3 à Bac+5.")).accepted


# --- Rythme ------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("Rythme d'alternance : 3j/2j", [Rhythm(3, 2, "d")]),
    ("rythme 4 jours en entreprise / 1 jour en cours", [Rhythm(4, 1, "d")]),
    ("Alternance 1 semaine en entreprise / 1 semaine en cours", [Rhythm(1, 1, "w")]),
    ("Rythme : 2 semaines en entreprise / 1 semaine en cours", [Rhythm(2, 1, "w")]),
    ("rythme 2s/1s", [Rhythm(2, 1, "w")]),
    ("Rythme : 1 semaine en cours / 2 semaines en entreprise", [Rhythm(2, 1, "w")]),
    ("3 jours de télétravail / 2 jours sur site", []),
    ("Nous offrons 5 semaines de congés et 10 jours de RTT", []),
])
def test_rythmes_detectes(text, expected):
    assert find_rhythms(norm(text)) == expected


@pytest.mark.parametrize("text", ["Rythme : 3j/2j", "Rythme 4j/1j", "alternance 1 semaine / 1 semaine en cours"])
def test_rythmes_incompatibles_refuses(text):
    v = evaluate(offer(description=text))
    assert not v.accepted and "rythme incompatible" in v.reason


def test_rythme_compatible_accepte():
    v = evaluate(offer(description="Rythme : 2 semaines en entreprise / 1 semaine en cours."))
    assert v.accepted and v.rhythm and not any("rythme" in f for f in v.flags)


def test_un_rythme_compatible_suffit_si_plusieurs():
    v = evaluate(offer(description="Rythme 3j/2j la 1ère année puis rythme 2s/1s ensuite."))
    assert v.accepted


def test_rythme_configurable():
    cfg = FilterConfig(accepted_rhythms=(parse_rhythm_spec("3j/2j"),))
    assert evaluate(offer(description="Rythme : 3j/2j"), cfg).accepted


def test_spec_de_rythme_invalide():
    with pytest.raises(ValueError):
        parse_rhythm_spec("deux sur un")


# --- Date de début -------------------------------------------------------------
def test_debut_trop_tot_refuse():
    v = evaluate(offer(description="Démarrage : septembre 2026."))
    assert not v.accepted and "début trop tôt" in v.reason


def test_debut_septembre_2027_accepte():
    v = evaluate(offer(description="Début de contrat : septembre 2027."))
    assert v.accepted and v.start_date == "2027-09-01"


def test_plusieurs_dates_on_garde_la_plus_tardive():
    assert evaluate(offer(description="À partir de septembre 2026 ou de janvier 2027, ou septembre 2027.")).accepted


def test_date_de_publication_nest_pas_un_debut():
    assert find_start_dates("", "publiée le 12/11/2026 par notre équipe") == []


def test_demarrage_immediat_refuse():
    v = evaluate(offer(description="Prise de poste : dès que possible."))
    assert not v.accepted and "immédiat" in v.reason


def test_rentree_2026_refusee():
    assert not evaluate(offer(description="Pour la rentrée 2026, rejoignez-nous.")).accepted


def test_date_dans_le_titre():
    assert not evaluate(offer(title="Développeur web alternance septembre 2026")).accepted


# --- Divers --------------------------------------------------------------------
def test_config_depuis_dict():
    cfg = FilterConfig.from_dict({"earliest_start": "2027-08-01", "accepted_rhythms": ["2s/1s"], "strict_web": True})
    assert cfg.earliest_start == date(2027, 8, 1) and cfg.strict_web


@pytest.mark.parametrize("url,key", [
    ("https://fr.linkedin.com/jobs/view/developpeur-web-alternance-at-acme-3912345678?refId=x", "linkedin:3912345678"),
    ("https://www.linkedin.com/jobs/view/3912345678/", "linkedin:3912345678"),
    ("https://www.hellowork.com/fr-fr/emplois/12345678.html?utm=a", "hellowork:12345678"),
    ("https://www.welcometothejungle.com/fr/companies/acme/jobs/dev-web_paris?q=1", "wttj:acme/dev-web_paris"),
    ("https://www.example.com/jobs/42/", "example.com/jobs/42"),
])
def test_cles_canoniques(url, key):
    assert canonical_key(url) == key


# --- Piste STAGE (28/04/2027 -> 18/06/2027) -----------------------------------
from jobbot.filtering.rules import find_duration_months  # noqa: E402

STAGE = FilterConfig(kind="stage")


def stage_offer(**kw) -> JobOffer:
    base = dict(title="Stage Développeur Web Full-Stack", contract="Stage", kind="stage",
                description="Rejoignez notre équipe produit pour un stage de 2 mois.")
    base.update(kw)
    return offer(**base)


def test_stage_valide_est_accepte():
    v = evaluate(stage_offer(), STAGE)
    assert v.accepted, v.reasons
    assert v.duration == "2 mois"
    assert not any("rythme" in f for f in v.flags)        # le rythme ne concerne pas un stage


@pytest.mark.parametrize("title,contract,expected", [
    ("Développeur web - Alternance", "Alternance", "alternance (pas un stage)"),
    ("Développeur web H/F", "CDI", "CDI"),
    ("Développeur web", "", "contrat non identifié comme stage"),
])
def test_stage_contrats_refuses(title, contract, expected):
    v = evaluate(stage_offer(title=title, contract=contract, description="Mission de développement."), STAGE)
    assert not v.accepted and v.reason == expected


def test_stage_ou_alternance_accepte_avec_avertissement():
    v = evaluate(stage_offer(title="Stage ou alternance - Développeur web"), STAGE)
    assert v.accepted and any("stage ou alternance" in f for f in v.flags)


def test_stage_contrat_anglais_intern():
    v = evaluate(stage_offer(title="Web Developer Intern", contract="Internship"), STAGE)
    assert v.accepted, v.reasons


def test_stage_de_fin_detudes_refuse():
    v = evaluate(stage_offer(description="Stage de fin d'études de 2 mois en développement web."), STAGE)
    assert not v.accepted and "fin d'études" in v.reason


@pytest.mark.parametrize("description,expected", [
    ("Stage de 6 mois à pourvoir.", 6),
    ("Durée : 2 à 3 mois", 2),
    ("Durée du stage : 8 semaines", 8 / 4.345),
    ("Stage (4-6 mois)", 4),
    ("Vous avez 6 mois d'expérience en PHP.", None),
    ("Période d'essai de 2 mois.", None),
])
def test_duree_de_stage(description, expected):
    found = find_duration_months("", norm(description))
    assert (found is None) if expected is None else found == pytest.approx(expected, abs=0.01)


def test_stage_trop_long_refuse():
    v = evaluate(stage_offer(description="Stage de 6 mois en développement web."), STAGE)
    assert not v.accepted and "trop long" in v.reason


def test_stage_plus_long_que_la_periode_signale():
    v = evaluate(stage_offer(description="Stage de 3 mois en développement web."), STAGE)
    assert v.accepted and any("plus longue" in f for f in v.flags)


def test_stage_duree_absente_signalee():
    v = evaluate(stage_offer(description="Rejoignez notre équipe produit."), STAGE)
    assert v.accepted and any("durée" in f for f in v.flags)


@pytest.mark.parametrize("description,accepted,reason", [
    ("Stage de 2 mois, début avril 2027.", True, ""),
    ("Stage de 2 mois à partir du 28/04/2027.", True, ""),
    ("Stage de 2 mois, début mai 2027.", True, ""),
    ("Stage de 2 mois, début janvier 2027.", False, "début trop tôt"),
    ("Stage de 2 mois, début septembre 2027.", False, "début trop tard"),
    ("Stage de 2 mois, démarrage immédiat.", False, "démarrage immédiat"),
])
def test_stage_dates(description, accepted, reason):
    v = evaluate(stage_offer(description=description), STAGE)
    assert v.accepted is accepted, v.reasons
    assert reason in v.reason


def test_stage_ignore_le_rythme_dalternance():
    v = evaluate(stage_offer(description="Stage de 2 mois. Rythme 3 jours / 2 jours en entreprise."), STAGE)
    assert v.accepted


def test_config_stage_depuis_yaml():
    cfg = FilterConfig.from_dict({"available_from": "2027-04-28", "available_until": "2027-06-18",
                                  "max_duration_months": 2}, kind="stage")
    assert cfg.kind == "stage" and cfg.available_until == date(2027, 6, 18) and cfg.max_duration_months == 2


@pytest.mark.parametrize("location", ["Le Plessis-Robinson", "Sceaux", "Argenteuil", "Courtaboeuf", "Fontenay-sous-Bois"])
def test_villes_idf_sans_departement(location):
    assert evaluate(offer(location=location)).accepted
