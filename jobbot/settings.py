"""Configuration centrale : chemins, variables d'environnement, fichiers YAML.

Aucun secret n'est écrit dans le code : tout vient du fichier `.env`
(ou des variables d'environnement du terminal).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

try:  # python-dotenv est optionnel : sans lui, on lit les variables du terminal
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

ROOT = Path(__file__).resolve().parent.parent

if load_dotenv:
    load_dotenv(ROOT / ".env")


class ConfigError(RuntimeError):
    """Erreur de configuration avec un message lisible par l'utilisateur."""


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_list(name: str, default: tuple[str, ...]) -> list[str]:
    raw = _env(name)
    if not raw:
        return list(default)
    return [part.strip() for part in raw.split(",") if part.strip()]


def _env_number(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def _default_resume_path() -> Path:
    """`resume_master.md`, ou l'ancien nom `resume_master_fde.md` s'il existe encore."""
    new = ROOT / "resumes" / "resume_master.md"
    old = ROOT / "resumes" / "resume_master_fde.md"
    return old if (not new.exists() and old.exists()) else new


@dataclass(frozen=True)
class Settings:
    # --- Chemins ---
    root: Path
    data_dir: Path
    outputs_dir: Path
    browser_profile_dir: Path
    db_path: Path
    profile_path: Path
    search_config_path: Path
    letter_template_path: Path
    resume_master_path: Path
    # --- LLM ---
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_fallback_models: tuple[str, ...]
    llm_tpm_limit: int
    llm_max_wait: float
    llm_timeout: float
    # --- Comptes ---
    linkedin_email: str
    linkedin_password: str
    ats_email: str
    ats_password: str
    # --- Divers ---
    scrape_headless: bool

    @classmethod
    def from_env(cls, root: Path = ROOT) -> "Settings":
        return cls(
            root=root,
            data_dir=root / "data",
            outputs_dir=root / "outputs" / "candidatures",
            browser_profile_dir=root / ".playwright_session",
            db_path=root / "data" / "jobbot.db",
            profile_path=Path(_env("PROFILE_PATH") or root / "profile.yaml"),
            search_config_path=root / "config" / "search.yaml",
            letter_template_path=root / "config" / "lettre_modele.txt",
            resume_master_path=Path(_env("RESUME_MASTER_PATH") or _default_resume_path()),
            llm_api_key=_env("LLM_API_KEY"),
            llm_base_url=_env("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/"),
            llm_model=_env("LLM_MODEL", "openai/gpt-oss-20b"),
            llm_fallback_models=tuple(
                _env_list("LLM_FALLBACK_MODELS", ("openai/gpt-oss-120b", "qwen/qwen3-32b"))
            ),
            llm_tpm_limit=int(_env_number("LLM_TPM_LIMIT", 6000)),
            llm_max_wait=_env_number("LLM_MAX_WAIT", 45),
            llm_timeout=_env_number("LLM_TIMEOUT", 60),
            linkedin_email=_env("LINKEDIN_EMAIL"),
            linkedin_password=_env("LINKEDIN_PASSWORD"),
            ats_email=_env("ATS_EMAIL"),
            ats_password=_env("ATS_PASSWORD"),
            scrape_headless=_env("SCRAPE_HEADLESS", "1") not in ("0", "false", "False", "non"),
        )

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"Fichier introuvable : {path}")
    with open(path, encoding="utf-8-sig") as handle:    # -sig : tolère le BOM du Bloc-notes
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"Le fichier {path} doit contenir un dictionnaire YAML.")
    return data


def load_search_config(settings: Settings) -> dict[str, Any]:
    return load_yaml(settings.search_config_path)


def load_resume_master(settings: Settings) -> str:
    """Lit le CV maître (Markdown) en normalisant les fins de ligne Windows."""
    path = settings.resume_master_path
    if not path.exists():
        raise ConfigError(
            f"CV maître introuvable : {path}\n"
            "Copie ton CV Markdown dans resumes\\resume_master.md "
            "(ou définis RESUME_MASTER_PATH dans .env)."
        )
    # utf-8-sig : retire le BOM qu'ajoute le Bloc-notes Windows (sinon « # Nom » s'affiche tel quel dans le PDF)
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_env()
    return _settings
