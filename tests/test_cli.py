"""Tests des commandes : run par défaut, envoyee."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from jobbot import cli
from jobbot.models import JobOffer
from jobbot.storage import OfferStore


@pytest.fixture
def env(settings, tmp_path: Path, monkeypatch):
    s = replace(settings, outputs_dir=tmp_path / "out", db_path=tmp_path / "data" / "jobbot.db",
                data_dir=tmp_path / "data")
    monkeypatch.setattr(cli, "get_settings", lambda: s)
    monkeypatch.setattr(cli, "_today", lambda: date(2026, 12, 10))
    offer = JobOffer(url="https://x.com/1", title="Dev web", company="Globex")
    folder = s.outputs_dir / "2026-12-10" / "03_globex_dev-web"
    folder.mkdir(parents=True)
    (folder / "offre.json").write_text(json.dumps(offer.to_dict()), encoding="utf-8")
    (folder / "Lettre_Motivation_Doe_Jane.txt").write_text("Madame, Monsieur,", encoding="utf-8")
    store = OfferStore(s.db_path)
    store.save(offer, "ready", folder=str(folder))
    store.close()
    return s, offer


def test_sans_argument_lance_run():
    assert cli._parse_args([]).command == "run"
    args = cli._parse_args(["-v"])
    assert args.command == "run" and args.verbose


def test_envoyee_marque_sent_et_regenere_le_recap(env):
    settings, offer = env
    assert cli.main(["envoyee", "03"]) == 0
    store = OfferStore(settings.db_path)
    assert store.get(offer.key).status == "sent"
    store.close()
    assert "Envoyée" in (settings.outputs_dir / "2026-12-10" / "recap.html").read_text(encoding="utf-8")


def test_envoyee_cherche_aussi_les_jours_precedents(env, monkeypatch):
    settings, offer = env
    monkeypatch.setattr(cli, "_today", lambda: date(2026, 12, 12))
    assert cli.main(["envoyee", "03"]) == 0
    store = OfferStore(settings.db_path)
    assert store.get(offer.key).status == "sent"
    store.close()


def test_envoyee_inconnu_retourne_2(env):
    settings, offer = env
    assert cli.main(["envoyee", "99"]) == 2
    store = OfferStore(settings.db_path)
    assert store.get(offer.key).status == "ready"
    store.close()


def test_envoyee_numero_court_ne_prend_pas_un_autre_dossier(env):
    settings, offer = env
    day = settings.outputs_dir / "2026-12-10"
    other = JobOffer(url="https://x.com/10", title="Autre", company="Initech")
    folder10 = day / "10_initech_autre"
    folder10.mkdir()
    (folder10 / "offre.json").write_text(json.dumps(other.to_dict()), encoding="utf-8")
    store = OfferStore(settings.db_path)
    store.save(other, "ready", folder=str(folder10))
    store.close()
    assert cli.main(["envoyee", "3"]) == 0          # « 3 » = dossier 03, jamais 3x_
    store = OfferStore(settings.db_path)
    assert store.get(offer.key).status == "sent" and store.get(other.key).status == "ready"
    store.close()
    assert cli.main(["envoyee", "1"]) == 2          # pas de dossier 01 : ne prend PAS 10_
