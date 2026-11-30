"""Accès typé à profile.yaml (ta source de vérité personnelle).

Le format de ton `profile.yaml` actuel est conservé tel quel. Trois clés optionnelles
sont lues si tu les ajoutes (valeurs par défaut sinon) :

    personal.postal_code        "94800"             (formulaires + lettre)
    target_role.start_date      "2027-09-01"        (champs « date de début »)
    target_role.level           "Bac+3 (Bachelor 3)" (champs « niveau d'études »)

Piste STAGE : la section optionnelle `internship_role` (mêmes clés que `target_role`, plus
`end_date`) remplace `target_role` pour les offres de stage. Voir `Profile.for_kind`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

import yaml

from .settings import ConfigError, Settings, load_yaml
from .textutils import french_date, norm

# Valeurs par défaut de la piste stage (surchargées par `internship_role` dans profile.yaml).
STAGE_DEFAULTS: dict[str, Any] = {
    "title": "Web Developer Full-Stack - Stage",
    "contract_type": "Stage",
    "availability": "Du 28/04/2027 au 18/06/2027",
    "start_date": "2027-04-28",
    "end_date": "2027-06-18",
    "rhythm": "Temps plein (stage)",
    "summary": ("Étudiant en informatique à Efrei Paris, je recherche un stage de développeur web / full-stack "
                "du 28 avril au 18 juin 2027 en Île-de-France."),
}


def _ascii_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", norm(text).title())


@dataclass
class Profile:
    raw: dict[str, Any]
    kind: str = "alternance"     # piste à laquelle s'applique `target_role` (voir for_kind)

    def for_kind(self, kind: str) -> "Profile":
        """Profil vu par une piste : pour un stage, `target_role` devient la cible de stage."""
        if kind == self.kind:
            return self
        if kind != "stage":
            raise ValueError(f"Piste inconnue : {kind!r}")
        raw = dict(self.raw)
        raw["target_role"] = {**(self.raw.get("target_role") or {}), **STAGE_DEFAULTS,
                              **(self.raw.get("internship_role") or {})}
        return Profile(raw, kind="stage")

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
    def end_iso(self) -> str:
        """Date de fin de disponibilité (stage uniquement, vide pour l'alternance)."""
        return str(self._target.get("end_date", "") or "")

    @property
    def rhythm(self) -> str:
        return str(self._target.get("rhythm", "2 semaines en entreprise / 1 semaine en cours"))

    @property
    def contract_label(self) -> str:
        return "stage" if self.kind == "stage" else "alternance"

    @property
    def search_goal(self) -> str:
        """Ce que tu cherches, en une phrase (utilisé par les prompts du CV, de la lettre et des formulaires)."""
        if self._target.get("goal"):
            return str(self._target["goal"])
        if self.kind == "stage":
            try:
                start, end = date.fromisoformat(self.start_iso), date.fromisoformat(self.end_iso)
                period = f"du {french_date(start)} au {french_date(end)}"
            except ValueError:
                period = str(self._target.get("availability", ""))
            return f"un stage de développeur web / full-stack {period}, en Île-de-France"
        return ("une alternance de développeur web / full-stack pour la 3e année (Bac+3), à partir de "
                f"septembre 2027, en Île-de-France, rythme {self.rhythm}")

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
                "fin": self.end_iso or "non applicable",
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
