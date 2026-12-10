"""Source du CV : `profile.yaml` (sections education / experience / projects / skills…).

Le CV est reconstruit en Markdown à partir du profil : il sert de SOURCE DE FAITS pour la
lettre de motivation (le bot ne produit plus de CV). Pour une
offre de stage, le profil vu par la piste stage (`internship_role`) fournit le titre et l'accroche.

`resumes/resume_master.md` ne sert plus que de secours, si `profile.yaml` ne contient ni
`education` ni `experience`.
"""

from __future__ import annotations

import re
from typing import Any

from ..profile import Profile
from ..settings import Settings, load_resume_master

CV_SECTIONS = ("education", "experience")

SKILL_LABELS = {
    "web_development": "Développement web",
    "programming_languages": "Langages de programmation",
    "databases_concepts": "Bases de données et concepts",
    "tools": "Outils",
    "soft_skills": "Savoir-être",
}


def has_cv_data(profile: Profile) -> bool:
    return any(profile.raw.get(key) for key in CV_SECTIONS)


def load_cv_master(settings: Settings, profile: Profile, kind: str = "alternance") -> str:
    """CV maître (Markdown) pour une piste : construit depuis profile.yaml, sinon resume_master.md."""
    view = profile.for_kind(kind)
    if has_cv_data(view):
        return build_cv_markdown(view)
    return load_resume_master(settings)


# --------------------------------------------------------------------------
# Construction du Markdown
# --------------------------------------------------------------------------
def _clean(value: Any) -> str:
    """Texte YAML (y compris les blocs « > ») sur une seule ligne, sans point final doublé."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _date(value: Any) -> str:
    """'2026-05' -> '05/2026' ; '2021' et 'Présent' inchangés."""
    text = _clean(value)
    match = re.fullmatch(r"(\d{4})-(\d{1,2})", text)
    return f"{int(match.group(2)):02d}/{match.group(1)}" if match else text


def _period(item: dict[str, Any]) -> str:
    start, end = _date(item.get("start_date")), _date(item.get("end_date"))
    if start and end and start != end:
        return f"{start} - {end}"
    return start or end


def _entry(title: str, *meta: str) -> str:
    parts = [f"**{title}**"] + [m for m in meta if m]
    return " | ".join(parts)


def _header(profile: Profile) -> list[str]:
    personal = profile.raw.get("personal") or {}
    target = profile.raw.get("target_role") or {}
    first, last = _clean(personal.get("first_name")), _clean(personal.get("last_name"))
    name = f"{first} {last.upper()}".strip() if (first or last) else profile.full_name
    tagline = " | ".join(x for x in (_clean(target.get("title")), _clean(target.get("availability")),
                                     _clean(target.get("rhythm")) if profile.kind == "alternance" else "") if x)
    linkedin = _clean(personal.get("linkedin"))
    contact = [_clean(personal.get("location") or personal.get("city")), profile.phone_local, profile.email,
               f"LinkedIn: [{linkedin}]({linkedin})" if linkedin else ""]
    lines = [f"# {name}"]
    if tagline:
        lines.append(f"**{tagline}**")
    lines.append(" | ".join(c for c in contact if c))
    return lines


def build_cv_markdown(profile: Profile) -> str:
    raw = profile.raw
    target = raw.get("target_role") or {}
    out = _header(profile)

    # L'accroche est obligatoire (c'est la section que l'IA adapte à chaque offre).
    summary = _clean(target.get("summary"))
    if not summary:
        student = f"Étudiant à {profile.school}" if profile.school else "Étudiant en informatique"
        summary = f"{student}, je recherche {profile.search_goal}."
    out += ["", "## RÉSUMÉ PROFESSIONNEL", summary]

    if raw.get("education"):
        out += ["", "## FORMATION"]
        for i, item in enumerate(raw["education"]):
            title = " - ".join(x for x in (_clean(item.get("institution")), _clean(item.get("degree"))) if x)
            out += ([""] if i else []) + [_entry(title, _period(item), _clean(item.get("location")))]
            out += [f"- {_clean(h)}" for h in item.get("highlights") or []]

    if raw.get("experience"):
        out += ["", "## EXPÉRIENCE PROFESSIONNELLE"]
        for i, item in enumerate(raw["experience"]):
            title = " - ".join(x for x in (_clean(item.get("title")), _clean(item.get("company"))) if x)
            out += ([""] if i else []) + [_entry(title, _period(item))]
            out += [f"- {_clean(b)}" for b in item.get("bullets") or []]

    if raw.get("projects"):
        out += ["", "## PROJETS ACADÉMIQUES"]
        for i, item in enumerate(raw["projects"]):
            tech = ", ".join(_clean(t) for t in item.get("technologies") or [])
            title = " - ".join(x for x in (_clean(item.get("name")), tech) if x)
            out += ([""] if i else []) + [_entry(title)]
            if item.get("description"):
                out.append(f"- {_clean(item['description'])}")
            out += [f"- {_clean(b)}" for b in item.get("bullets") or []]

    skills = raw.get("skills") or {}
    if skills:
        out += ["", "## COMPÉTENCES TECHNIQUES"]
        for key, values in skills.items():
            label = SKILL_LABELS.get(key, str(key).replace("_", " ").capitalize())
            text = ", ".join(_clean(v) for v in values) if isinstance(values, list) else _clean(values)
            out.append(f"- **{label} :** {text}")

    languages = raw.get("languages") or []
    if languages:
        parts = []
        for lang in languages:
            if isinstance(lang, dict):
                parts.append(" : ".join(x for x in (_clean(lang.get("language")), _clean(lang.get("level"))) if x))
            else:
                parts.append(_clean(lang))
        out += ["", "## LANGUES", "- " + " | ".join(parts)]

    interests = raw.get("interests") or []
    if interests:
        out += ["", "## CENTRES D'INTÉRÊT", "- " + ", ".join(_clean(i) for i in interests)]

    return "\n".join(out) + "\n"
