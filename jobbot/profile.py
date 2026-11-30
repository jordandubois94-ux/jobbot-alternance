"""Accès typé à profile.yaml (ta source de vérité personnelle).

Le format de ton `profile.yaml` actuel est conservé tel quel. Trois clés optionnelles
sont lues si tu les ajoutes (valeurs par défaut sinon) :

    personal.postal_code        "94800"             (formulaires + lettre)
    target_role.start_date      "2027-09-01"        (champs « date de début »)
    target_role.level           "Bac+3 (Bachelor 3)" (champs « niveau d'études »)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import yaml

from .settings import ConfigError, Settings, load_yaml
from .textutils import norm


def _ascii_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", norm(text).title())


@dataclass
class Profile:
    raw: dict[str, Any]

    # --- Identité -------------------------------------------------------
    @property
    def _personal(self) -> dict[str, Any]:
        return self.raw.get("personal", {}) or {}

    @property
    def _target(self) -> dict[str, Any]:
        return self.raw.get("target_role", {}) or {}

    @property
    def first_name(self) -> str:
        return str(self._personal.get("first_name", ""))

    @property
    def last_name(self) -> str:
        return str(self._personal.get("last_name", ""))

    @property
    def full_name(self) -> str:
        return str(self._personal.get("full_name") or f"{self.first_name} {self.last_name}").strip()

    @property
    def email(self) -> str:
        return str(self._personal.get("email", ""))

    @property
    def phone(self) -> str:
        return str(self._personal.get("phone", ""))

    @property
    def phone_local(self) -> str:
        return str(self._personal.get("phone_local") or self.phone)

    @property
    def city(self) -> str:
        return str(self._personal.get("city", ""))

    @property
    def postal_code(self) -> str:
        return str(self._personal.get("postal_code", ""))

    @property
    def country(self) -> str:
        return str(self._personal.get("country", "France"))

    @property
    def linkedin(self) -> str:
        return str(self._personal.get("linkedin", ""))

    @property
    def work_authorization(self) -> str:
        return str(self._personal.get("work_authorization", ""))

    # --- Études / cible -------------------------------------------------
    @property
    def school(self) -> str:
        education = self.raw.get("education") or []
        return str(education[0].get("institution", "")) if education else ""

    @property
    def level(self) -> str:
        return str(self._target.get("level", "Bac+3 (Bachelor 3)"))

    @property
    def start_iso(self) -> str:
        return str(self._target.get("start_date", "2027-09-01"))

    @property
    def rhythm(self) -> str:
        return str(self._target.get("rhythm", "2 semaines en entreprise / 1 semaine en cours"))

    # --- Noms de fichiers -------------------------------------------------
    @property
    def file_suffix(self) -> str:
        """'Dubois_Jordan' -> CV_Dubois_Jordan.pdf (sans accents ni espaces)."""
        return f"{_ascii_name(self.last_name)}_{_ascii_name(self.first_name)}"

    # --- Texte pour les prompts --------------------------------------------
    def facts_text(self, sections: tuple[str, ...] = ("target_role", "education", "experience", "projects",
                                                      "skills", "languages", "voice_notes")) -> str:
        subset = {k: self.raw[k] for k in sections if k in self.raw}
        return yaml.safe_dump(subset, allow_unicode=True, sort_keys=False, width=1000)

    def form_text(self) -> str:
        """Version courte (identité + cible + études) pour le remplissage de formulaires."""
        base = {
            "identité": {
                "prénom": self.first_name, "nom": self.last_name, "email": self.email,
                "téléphone": self.phone, "ville": self.city, "code_postal": self.postal_code,
                "pays": self.country, "linkedin": self.linkedin,
                "autorisation_de_travail": self.work_authorization,
            },
            "recherche": {
                "contrat": self._target.get("contract_type", "Alternance"),
                "début": self._target.get("availability", "À partir de 09/2027"),
                "rythme": self.rhythm, "niveau": self.level,
            },
            "études": [{"école": e.get("institution"), "diplôme": e.get("degree")}
                       for e in (self.raw.get("education") or [])[:1]],
        }
        return yaml.safe_dump(base, allow_unicode=True, sort_keys=False, width=1000)


def load_profile(settings: Settings) -> Profile:
    if not settings.profile_path.exists():
        raise ConfigError(
            f"profile.yaml introuvable : {settings.profile_path}\n"
            "Copie ton profile.yaml à la racine du projet "
            "(ou pars de profile.example.yaml)."
        )
    data = load_yaml(settings.profile_path)
    profile = Profile(data)
    if not profile.first_name or not profile.last_name:
        raise ConfigError("profile.yaml : personal.first_name et personal.last_name sont obligatoires.")
    return profile
