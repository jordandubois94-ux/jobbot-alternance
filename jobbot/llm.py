"""Client LLM unique pour tout le projet (API compatible OpenAI, Groq par défaut).

Ce que ce module gère pour que le reste du code n'ait pas à s'en soucier :

* **Limites de débit (429)** : on lit `retry-after` (ou « try again in 7.6s » dans le
  message), on attend si c'est raisonnable, sinon on bascule tout de suite sur le
  modèle de secours suivant. Un quota *journalier* épuisé met le modèle de côté
  pour le reste de la session.
* **Budget de tokens par minute (TPM/OTPM)** : une fenêtre glissante de 60 s estime
  les tokens déjà consommés (prompt + `max_tokens` demandés) et fait patienter
  *avant* d'envoyer la requête, au lieu de provoquer un 429.
* **`reasoning_effort`** : envoyé en « low » aux modèles à raisonnement
  (gpt-oss, qwen). Si un modèle le refuse (erreur 400), on le retire pour ce modèle
  et on réessaie sans.
* **Réponses vides** : un modèle à raisonnement peut consommer tout `max_tokens`
  en « réflexion » et ne rien renvoyer. On double alors `max_tokens` une fois,
  puis on bascule.
* **Bascule automatique** vers `LLM_FALLBACK_MODELS` en cas d'échec persistant.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict, deque
from typing import Any, Callable

import openai
from openai import OpenAI

from .settings import Settings

log = logging.getLogger("jobbot.llm")


class LLMError(RuntimeError):
    """Erreur définitive : tous les modèles ont échoué (ou la clé API est invalide)."""


class _SwitchModel(Exception):
    """Interne : abandonner le modèle courant et passer au suivant."""


# Motif du nom de modèle -> valeur de reasoning_effort à envoyer.
REASONING_EFFORT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"gpt-oss", re.IGNORECASE), "low"),
    (re.compile(r"qwen", re.IGNORECASE), "low"),
)

_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)", re.IGNORECASE)
_RETRY_IN = re.compile(r"try again in\s*((?:\d+(?:\.\d+)?\s*(?:ms|h|m|s)\s*)+)", re.IGNORECASE)
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


# --------------------------------------------------------------------------
# Fonctions utilitaires pures (testées dans tests/test_llm.py)
# --------------------------------------------------------------------------
def parse_duration(text: str) -> float | None:
    """'1m26.4s' -> 86.4 ; '850ms' -> 0.85 ; '7.66s' -> 7.66."""
    parts = _DURATION.findall(text or "")
    if not parts:
        return None
    factor = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
    return sum(float(value) * factor[unit.lower()] for value, unit in parts)


def retry_after_seconds(exc: Exception) -> float | None:
    """Délai conseillé par le serveur après un 429 (en-tête puis message)."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw = headers.get("retry-after")
        if raw:
            try:
                return float(raw)
            except ValueError:
                pass
    match = _RETRY_IN.search(str(exc))
    return parse_duration(match.group(1)) if match else None


def is_daily_limit(exc: Exception) -> bool:
    """Quota par jour (TPD / RPD) : inutile d'attendre, on change de modèle."""
    return bool(re.search(r"per day|\bTPD\b|\bRPD\b", str(exc), re.IGNORECASE))


def strip_reasoning(text: str) -> str:
    """Retire les blocs <think>…</think> que certains modèles laissent dans la réponse."""
    return _THINK_BLOCK.sub("", text or "").strip()


def extract_json(text: str) -> Any:
    """Premier objet/tableau JSON valide d'un texte (tolère ```json et bavardage autour)."""
    text = strip_reasoning(text)
    text = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", text.strip())
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(text[index:])
                return value
            except json.JSONDecodeError:
                continue
    raise ValueError("aucun JSON valide dans la réponse du modèle")


def estimate_tokens(messages: list[dict[str, str]], max_tokens: int) -> int:
    """Estimation prudente : ~3 caractères par token en français + sortie maximale."""
    return sum(len(m["content"]) for m in messages) // 3 + max_tokens


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------
class LLMClient:
    MAX_ATTEMPTS = 4          # tentatives par modèle (429 / erreurs réseau / 5xx)
    TOKEN_CEILING = 4000      # plafond quand on double max_tokens

    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        if client is None and not settings.llm_api_key:
            raise LLMError(
                "LLM_API_KEY manquante. Renseigne-la dans le fichier .env "
                "(voir .env.example)."
            )
        self.settings = settings
        # max_retries=0 : c'est NOTRE logique qui gère les 429, pas celle du SDK.
        self._client = client or OpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout,
            max_retries=0,
        )
        self.models: list[str] = [settings.llm_model] + [
            m for m in settings.llm_fallback_models if m != settings.llm_model
        ]
        self._sleep = sleep
        self._clock = clock
        self._no_effort: set[str] = set()      # modèles qui refusent reasoning_effort
        self._exhausted: set[str] = set()      # modèles à quota journalier épuisé
        self._windows: dict[str, deque[tuple[float, int]]] = defaultdict(deque)
        self._models_checked = False

    # ---- API publique ---------------------------------------------------
    def complete(self, prompt: str, *, system: str | None = None, max_tokens: int = 800,
                 temperature: float = 0.2) -> str:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self._complete(messages, max_tokens=max_tokens, temperature=temperature)

    def complete_json(self, prompt: str, *, system: str | None = None, max_tokens: int = 800) -> Any:
        """Réponse JSON ; un seul essai de réparation si le JSON est invalide."""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        text = self._complete(messages, max_tokens=max_tokens, temperature=0.1)
        try:
            return extract_json(text)
        except ValueError:
            messages += [
                {"role": "assistant", "content": text},
                {"role": "user", "content": "Ta réponse n'est pas un JSON valide. "
                                            "Réponds UNIQUEMENT avec le JSON, sans texte autour."},
            ]
            text = self._complete(messages, max_tokens=max_tokens, temperature=0.0)
            try:
                return extract_json(text)
            except ValueError as exc:
                raise LLMError(f"Réponse JSON invalide après réparation : {text[:200]!r}") from exc

    def list_models(self) -> list[str]:
        return sorted(m.id for m in self._client.models.list().data)

    # ---- Boucle de bascule entre modèles --------------------------------
    def _complete(self, messages: list[dict[str, str]], *, max_tokens: int, temperature: float) -> str:
        self._check_models_once()
        candidates = [m for m in self.models if m not in self._exhausted]
        if not candidates:
            raise LLMError("Quota journalier épuisé sur tous les modèles configurés.")
        failures: list[str] = []
        for model in candidates:
            try:
                return self._complete_with_model(model, messages, max_tokens, temperature)
            except _SwitchModel as exc:
                failures.append(f"{model} : {exc}")
                log.warning("Modèle %s abandonné (%s)", model, exc)
        raise LLMError("Tous les modèles ont échoué -> " + " | ".join(failures))

    def _complete_with_model(self, model: str, messages: list[dict[str, str]],
                             max_tokens: int, temperature: float) -> str:
        current_max = max_tokens
        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            self._pace(model, estimate_tokens(messages, current_max))
            kwargs: dict[str, Any] = {
                "model": model, "messages": messages,
                "temperature": temperature, "max_tokens": current_max,
            }
            effort = self._effort_for(model)
            if effort:
                kwargs["extra_body"] = {"reasoning_effort": effort}
            try:
                response = self._client.chat.completions.create(**kwargs)
            except openai.RateLimitError as exc:
                wait = retry_after_seconds(exc)
                if is_daily_limit(exc):
                    self._exhausted.add(model)
                    raise _SwitchModel("quota journalier épuisé") from exc
                if wait is not None and wait > self.settings.llm_max_wait:
                    raise _SwitchModel(f"limite de débit, attente de {wait:.0f}s jugée trop longue") from exc
                self._wait(wait if wait is not None else 2.0 * attempt, "limite de débit (429)")
                continue
            except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
                raise LLMError("Clé API refusée (401/403) : vérifie LLM_API_KEY dans .env.") from exc
            except openai.NotFoundError as exc:
                raise _SwitchModel("modèle introuvable") from exc
            except openai.BadRequestError as exc:
                if effort and "reasoning_effort" in str(exc).lower():
                    self._no_effort.add(model)
                    log.info("%s refuse reasoning_effort : on réessaie sans.", model)
                    continue
                raise _SwitchModel(f"requête refusée ({str(exc)[:120]})") from exc
            except (openai.APIConnectionError, openai.InternalServerError) as exc:
                if attempt == self.MAX_ATTEMPTS:
                    raise _SwitchModel(f"erreur réseau/serveur ({type(exc).__name__})") from exc
                self._wait(2.0 * attempt, f"erreur réseau/serveur ({type(exc).__name__})")
                continue
            except openai.APIStatusError as exc:
                # 413 = requête plus grosse que la limite du modèle : un autre modèle passera peut-être.
                raise _SwitchModel(f"erreur HTTP {exc.status_code}") from exc

            choice = response.choices[0]
            text = strip_reasoning(choice.message.content or "")
            self._record(model, response, messages, current_max)
            if text:
                return text
            if getattr(choice, "finish_reason", "") == "length" and current_max < self.TOKEN_CEILING:
                current_max = min(current_max * 2, self.TOKEN_CEILING)
                log.info("Réponse vide (raisonnement trop long) : max_tokens relevé à %d", current_max)
                continue
            raise _SwitchModel("réponse vide")
        raise _SwitchModel("tentatives épuisées")

    # ---- Détails internes ----------------------------------------------
    def _effort_for(self, model: str) -> str | None:
        if model in self._no_effort:
            return None
        for pattern, value in REASONING_EFFORT_RULES:
            if pattern.search(model):
                return value
        return None

    def _wait(self, seconds: float, reason: str) -> None:
        seconds = max(0.0, seconds) + 0.5
        log.info("Pause de %.1fs : %s", seconds, reason)
        self._sleep(seconds)

    def _pace(self, model: str, estimate: int) -> None:
        """Fait patienter pour rester sous le budget TPM sur 60 s glissantes."""
        limit = self.settings.llm_tpm_limit
        if limit <= 0:
            return
        window = self._windows[model]
        while True:
            now = self._clock()
            while window and now - window[0][0] >= 60:
                window.popleft()
            used = sum(tokens for _, tokens in window)
            # Fenêtre vide : on envoie quand même (une requête seule peut dépasser le budget).
            if not window or used + estimate <= limit:
                return
            self._wait(window[0][0] + 60 - now, f"budget de {limit} tokens/min presque atteint")

    def _record(self, model: str, response: Any, messages: list[dict[str, str]], max_tokens: int) -> None:
        usage = getattr(response, "usage", None)
        total = getattr(usage, "total_tokens", None)
        self._windows[model].append((self._clock(), total or estimate_tokens(messages, max_tokens)))

    def _check_models_once(self) -> None:
        """Écarte les modèles qui n'existent plus chez le fournisseur (catalogue changeant)."""
        if self._models_checked:
            return
        self._models_checked = True
        try:
            available = set(self.list_models())
        except Exception as exc:  # le fournisseur peut ne pas exposer /models
            log.debug("Liste des modèles indisponible (%s) : configuration conservée.", exc)
            return
        kept = [m for m in self.models if m in available]
        dropped = [m for m in self.models if m not in available]
        if dropped:
            log.warning("Modèles absents du catalogue, ignorés : %s", ", ".join(dropped))
        if kept:
            self.models = kept
