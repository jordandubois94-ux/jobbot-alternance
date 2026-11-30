"""Tests du client LLM avec un faux client OpenAI : aucun appel réseau."""

from types import SimpleNamespace

import openai
import pytest

from dataclasses import replace

from jobbot.llm import (
    LLMClient, LLMError, extract_json, is_daily_limit, parse_duration, retry_after_seconds, strip_reasoning,
)


def _exc(cls, message: str, status: int, headers: dict | None = None):
    """Crée une exception du SDK openai SANS appeler son constructeur.

    Les constructeurs dépendent de détails internes de la bibliothèque HTTP (httpx, httpx2…) qui
    changent d'une version à l'autre ; le client LLM n'utilise que str(exc), exc.response.headers
    et exc.status_code, donc on ne renseigne que cela.
    """
    exc = cls.__new__(cls)
    Exception.__init__(exc, message)
    exc.message = message
    exc.status_code = status
    exc.response = SimpleNamespace(status_code=status, headers=headers or {})
    exc.body = None
    return exc


def rate_limit(message="Rate limit reached. Please try again in 3.5s.", headers=None):
    return _exc(openai.RateLimitError, message, 429, headers)


def bad_request(message="bad"):
    return _exc(openai.BadRequestError, message, 400)


def completion(text, finish="stop", tokens=100):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=finish)],
        usage=SimpleNamespace(total_tokens=tokens),
    )


class FakeOpenAI:
    """Rejoue une liste de réponses/exceptions et mémorise les appels reçus."""
    def __init__(self, *script, models=None):
        self.script = list(script)
        self.calls = []
        self._models = models
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.models = SimpleNamespace(list=self._list)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def _list(self):
        if self._models is None:
            raise RuntimeError("pas de /models")
        return SimpleNamespace(data=[SimpleNamespace(id=m) for m in self._models])


def make(settings, *script, **kw):
    sleeps = []
    client = FakeOpenAI(*script, models=kw.pop("models", None))
    llm = LLMClient(settings, client=client, sleep=sleeps.append, clock=kw.pop("clock", lambda: 0.0))
    return llm, client, sleeps


# --- Fonctions pures -----------------------------------------------------------
@pytest.mark.parametrize("text,expected", [("7.66s", 7.66), ("1m26.4s", 86.4), ("850ms", 0.85), ("2h3m", 7380), ("rien", None)])
def test_parse_duration(text, expected):
    assert parse_duration(text) == pytest.approx(expected) if expected is not None else parse_duration(text) is None


def test_retry_after_depuis_en_tete_et_message():
    assert retry_after_seconds(rate_limit(headers={"retry-after": "12"})) == 12.0
    assert retry_after_seconds(rate_limit("Limit reached. Please try again in 1m2.5s. Thanks")) == pytest.approx(62.5)
    assert retry_after_seconds(rate_limit("Limit reached")) is None


def test_limite_journaliere():
    assert is_daily_limit(rate_limit("Rate limit reached on tokens per day (TPD): Limit 100000"))
    assert not is_daily_limit(rate_limit("Rate limit reached on tokens per minute (TPM)"))


def test_extract_json_et_strip_reasoning():
    assert extract_json('Voici :\n```json\n{"a": [1, 2]}\n```') == {"a": [1, 2]}
    assert extract_json("<think>blabla {x}</think> {\"ok\": true}") == {"ok": True}
    assert strip_reasoning("<think>pense</think>Bonjour") == "Bonjour"
    with pytest.raises(ValueError):
        extract_json("pas de json")


# --- Client ----------------------------------------------------------------------
def test_succes_simple_envoie_reasoning_effort_low_a_gpt_oss(settings):
    llm, client, _ = make(settings, completion("Bonjour"))
    assert llm.complete("salut") == "Bonjour"
    assert client.calls[0]["extra_body"] == {"reasoning_effort": "low"}
    assert client.calls[0]["model"] == "openai/gpt-oss-20b"


def test_429_attend_le_delai_conseille_puis_reessaie(settings):
    llm, client, sleeps = make(settings, rate_limit(headers={"retry-after": "3"}), completion("ok"))
    assert llm.complete("x") == "ok"
    assert sleeps == [3.5]
    assert [c["model"] for c in client.calls] == ["openai/gpt-oss-20b"] * 2


def test_429_avec_attente_trop_longue_bascule_sur_le_modele_de_secours(settings):
    llm, client, sleeps = make(settings, rate_limit(headers={"retry-after": "600"}), completion("secours"))
    assert llm.complete("x") == "secours"
    assert client.calls[1]["model"] == "openai/gpt-oss-120b" and sleeps == []


def test_quota_journalier_met_le_modele_de_cote_pour_la_session(settings):
    llm, client, _ = make(settings, rate_limit("tokens per day (TPD) reached"), completion("a"), completion("b"))
    assert llm.complete("1") == "a"
    assert llm.complete("2") == "b"
    assert [c["model"] for c in client.calls] == ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "openai/gpt-oss-120b"]


def test_reasoning_effort_refuse_est_retire_pour_ce_modele(settings):
    settings = replace(settings, llm_model="qwen/qwen3-32b", llm_fallback_models=())
    llm, client, _ = make(settings, bad_request("reasoning_effort is not supported with this model"),
                          completion("ok"), completion("encore"))
    assert llm.complete("x") == "ok"
    assert "extra_body" in client.calls[0] and "extra_body" not in client.calls[1]
    llm.complete("y")
    assert "extra_body" not in client.calls[2]   # mémorisé : on ne le renvoie plus


def test_modele_sans_raisonnement_nenvoie_pas_reasoning_effort(settings):
    settings = replace(settings, llm_model="llama-3.3-70b-versatile", llm_fallback_models=())
    llm, client, _ = make(settings, completion("ok"))
    llm.complete("x")
    assert "extra_body" not in client.calls[0]


def test_reponse_vide_par_epuisement_des_tokens_double_max_tokens(settings):
    llm, client, _ = make(settings, completion("", finish="length"), completion("enfin"))
    assert llm.complete("x", max_tokens=500) == "enfin"
    assert [c["max_tokens"] for c in client.calls] == [500, 1000]


def test_tous_les_modeles_en_echec_leve_llmerror(settings):
    err = lambda: _exc(openai.NotFoundError, "introuvable", 404)
    llm, _, _ = make(settings, err(), err(), err())
    with pytest.raises(LLMError, match="Tous les modèles ont échoué"):
        llm.complete("x")


def test_cle_invalide_est_une_erreur_definitive(settings):
    auth = _exc(openai.AuthenticationError, "401", 401)
    llm, client, _ = make(settings, auth)
    with pytest.raises(LLMError, match="Clé API"):
        llm.complete("x")
    assert len(client.calls) == 1   # pas de bascule inutile


def test_413_requete_trop_grosse_bascule(settings):
    too_big = _exc(openai.APIStatusError, "Request too large", 413)
    llm, client, _ = make(settings, too_big, completion("ok"))
    assert llm.complete("x") == "ok" and client.calls[1]["model"] == "openai/gpt-oss-120b"


def test_modeles_absents_du_catalogue_sont_ecartes(settings):
    llm, client, _ = make(settings, completion("ok"), models=["openai/gpt-oss-120b", "llama-3.3-70b-versatile"])
    llm.complete("x")
    assert llm.models == ["openai/gpt-oss-120b"] and client.calls[0]["model"] == "openai/gpt-oss-120b"


def test_pacing_tpm_fait_patienter_avant_denvoyer(settings):
    settings = replace(settings, llm_tpm_limit=1000, llm_fallback_models=())
    now = [0.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    client = FakeOpenAI(completion("a", tokens=900), completion("b", tokens=100))
    llm = LLMClient(settings, client=client, sleep=sleep, clock=lambda: now[0])
    llm.complete("x", max_tokens=100)           # consomme ~900 tokens dans la fenêtre
    llm.complete("y", max_tokens=300)           # 900 + estimation > 1000 -> doit attendre ~60 s
    assert sleeps and 59 <= sleeps[0] <= 61


def test_json_invalide_une_seule_reparation(settings):
    llm, client, _ = make(settings, completion("pas du json"), completion('{"ok": 1}'))
    assert llm.complete_json("x") == {"ok": 1}
    assert len(client.calls) == 2
    llm2, _, _ = make(settings, completion("non"), completion("toujours non"))
    with pytest.raises(LLMError):
        llm2.complete_json("x")


def test_cle_absente_message_clair(settings):
    with pytest.raises(LLMError, match="LLM_API_KEY"):
        LLMClient(replace(settings, llm_api_key=""))
