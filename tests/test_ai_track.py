"""Offres IA : acceptées (domaine qui intéresse le candidat), sauf si include_ai: false."""

import pytest

from jobbot.filtering import FilterConfig, evaluate
from jobbot.filtering.rules import check_role
from jobbot.models import JobOffer

ALT = {"earliest_start": "2027-06-01", "accepted_rhythms": ["2s/1s"]}


def offer(title):
    return JobOffer(url="https://x/1", source="t", title=title, company="Globex", location="Paris")


@pytest.mark.parametrize("title", [
    "Alternance - Développeur IA H/F",
    "Alternant Machine Learning Engineer",
    "Apprenti Data Scientist",
    "Alternance ingénieur IA générative / LLM",
    "Alternance AI Engineer",
    "Alternance Intelligence Artificielle - Python",
    "Alternance en Machine-Learning H/F",
    "Alternance Grands Modèles de Langage",
])
def test_offres_ia_acceptees_avec_point_dattention(title):
    reason, flags = check_role(offer(title), FilterConfig.from_dict(ALT))
    assert reason is None, reason
    assert any("IA" in f for f in flags)
    assert evaluate(offer(title), FilterConfig.from_dict(ALT)).accepted


def test_stage_ia_accepte():
    cfg = FilterConfig.from_dict({"available_from": "2027-04-28", "available_until": "2027-06-18"}, kind="stage")
    assert evaluate(offer("Stage Développeur IA / LLM"), cfg).accepted


def test_ia_desactivable():
    reason, _ = check_role(offer("Alternance Machine Learning Engineer"), FilterConfig.from_dict({**ALT, "include_ai": False}))
    assert reason and "hors cible" in reason


@pytest.mark.parametrize("title", ["Alternance Data Analyst", "Alternance Marketing IA", "Alternance commercial solutions IA"])
def test_postes_non_techniques_toujours_refuses(title):
    reason, _ = check_role(offer(title), FilterConfig.from_dict(ALT))
    assert reason
