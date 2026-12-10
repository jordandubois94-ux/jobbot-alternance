"""Le CV est construit à partir de profile.yaml (resume_master.md ne sert plus que de secours)."""

from dataclasses import replace
from pathlib import Path

import pytest

from jobbot.documents.cv_source import build_cv_markdown, has_cv_data, load_cv_master
from jobbot.profile import Profile

RAW = {
    "personal": {"full_name": "Jane Doe", "first_name": "Jane", "last_name": "Doe", "email": "jane@example.com",
                 "phone_local": "07 00 00 00 00", "location": "Paris, France",
                 "linkedin": "https://www.linkedin.com/in/jane/"},
    "target_role": {"title": "Web Developer - Alternance", "availability": "À partir de 09/2027",
                    "rhythm": "2 semaines entreprise / 1 semaine cours",
                    "summary": "Étudiante à Efrei Paris, je cherche une alternance à partir de 09/2027."},
    "internship_role": {"title": "Web Developer - Stage", "availability": "Du 28/04/2027 au 18/06/2027",
                        "summary": "Étudiante à Efrei Paris, je cherche un stage du 28 avril au 18 juin 2027."},
    "education": [{"institution": "Efrei Paris", "degree": "Bachelor (B2)", "location": "Villejuif, France",
                   "start_date": "2025-09", "end_date": "Présent", "highlights": ["Cours : web, MySQL"]}],
    "experience": [{"title": "Web Developer Intern", "company": "Acme", "start_date": "2026-05",
                    "end_date": "2026-06", "bullets": ["Refonte du site en PHP et MySQL"]}],
    "projects": [{"name": "Car Rental", "technologies": ["Java", "POO"], "description": "Application console.\n"}],
    "skills": {"web_development": ["HTML", "CSS"], "tools": ["Git"], "custom_things": ["X"]},
    "languages": [{"language": "Français", "level": "Langue maternelle"}, {"language": "Anglais", "level": "B2"}],
    "interests": ["Sport (athlétisme)", "Voyage"],
}


def test_cv_construit_depuis_le_yaml():
    md = build_cv_markdown(Profile(RAW))
    lines = md.split("\n")
    assert lines[0] == "# Jane DOE"
    assert lines[1] == "**Web Developer - Alternance | À partir de 09/2027 | 2 semaines entreprise / 1 semaine cours**"
    assert "Paris, France | 07 00 00 00 00 | jane@example.com | LinkedIn: [" in lines[2]
    assert RAW["target_role"]["summary"] in md
    assert "**Efrei Paris - Bachelor (B2)** | 09/2025 - Présent | Villejuif, France" in md
    assert "**Web Developer Intern - Acme** | 05/2026 - 06/2026" in md
    assert "**Car Rental - Java, POO**\n- Application console." in md
    assert "- **Développement web :** HTML, CSS" in md and "- **Outils :** Git" in md
    assert "- **Custom things :** X" in md
    assert "- Français : Langue maternelle | Anglais : B2" in md
    assert "- Sport (athlétisme), Voyage" in md


def test_cv_de_stage_utilise_internship_role():
    md = build_cv_markdown(Profile(RAW).for_kind("stage"))
    assert md.split("\n")[1].startswith("**Web Developer - Stage | Du 28/04/2027 au 18/06/2027")
    assert "stage du 28 avril au 18 juin 2027" in md


def test_accroche_par_defaut_si_summary_absent():
    raw = {**RAW, "target_role": {"title": "Web Developer"}}
    md = build_cv_markdown(Profile(raw))
    assert "Étudiant à Efrei Paris, je recherche une alternance" in md


def test_sections_absentes_omises():
    md = build_cv_markdown(Profile({**{k: RAW[k] for k in ("personal", "target_role", "education")}}))
    assert "## FORMATION" in md and "## PROJETS" not in md and "## LANGUES" not in md


def test_source_du_cv(settings, tmp_path: Path):
    md_path = tmp_path / "cv.md"
    md_path.write_text("# Ancien CV\n", encoding="utf-8")
    s = replace(settings, resume_master_path=md_path)
    assert has_cv_data(Profile(RAW))
    assert load_cv_master(s, Profile(RAW), "stage").startswith("# Jane DOE")
    # Profil sans sections de CV : on retombe sur resume_master.md
    assert load_cv_master(s, Profile({"personal": RAW["personal"]}), "alternance") == "# Ancien CV\n"
