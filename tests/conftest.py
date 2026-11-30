"""Fixtures partagées : réglages de test isolés (aucun accès réseau, aucune clé API réelle)."""

from dataclasses import replace
from pathlib import Path

import pytest

from jobbot.settings import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = Settings.from_env(tmp_path)
    return replace(
        base, llm_api_key="test-key", llm_model="openai/gpt-oss-20b",
        llm_fallback_models=("openai/gpt-oss-120b", "qwen/qwen3-32b"),
        llm_tpm_limit=0, llm_max_wait=45.0,
    )


MASTER_MD = """# Jane DOE
Web Developer - Alternance à partir de 09/2027
Villejuif, France | 07 00 00 00 00 | jane@example.com

## RÉSUMÉ PROFESSIONNEL
Étudiante en B2 d'informatique à Efrei Paris avec une première expérience **Full-stack** : **HTML, CSS, JavaScript, PHP et MySQL**. Recherche une alternance en Île-de-France à partir de 09/2027.

## EXPÉRIENCE PROFESSIONNELLE

### Web Developer Intern - Acme | 05/2026 - 06/2026
- Refonte du site en **PHP** et **MySQL**

## COMPÉTENCES TECHNIQUES
- **Web :** HTML, CSS, JavaScript, PHP
"""


@pytest.fixture
def master_md() -> str:
    return MASTER_MD


@pytest.fixture
def profile():
    from jobbot.profile import Profile
    return Profile({
        "personal": {"first_name": "Jane", "last_name": "Doe", "full_name": "Jane Doe", "email": "jane@example.com",
                     "phone": "+33 7 00 00 00 00", "phone_local": "07 00 00 00 00", "city": "Villejuif",
                     "postal_code": "94800", "country": "France", "linkedin": "https://www.linkedin.com/in/jane",
                     "work_authorization": "Citoyenne française"},
        "target_role": {"availability": "À partir de 09/2027", "start_date": "2027-09-01"},
        "education": [{"institution": "Efrei Paris", "degree": "Bachelor"}],
        "voice_notes": {"instructions": "Direct et concret."},
    })
