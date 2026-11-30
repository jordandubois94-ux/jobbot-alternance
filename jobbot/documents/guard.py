"""Garde-fou « RÈGLE ABSOLUE » : ne jamais inventer de compétence.

Trois protections se combinent :

1. **Redaction en entrée** : avant d'envoyer le texte de l'offre au LLM, toute technologie
   qui n'est PAS dans ton CV maître est remplacée par « [techno] ». Le modèle ne peut pas
   recopier ce qu'il ne voit pas.
2. **Consigne explicite** dans les prompts (liste des seules technologies autorisées).
3. **Validation en sortie** : tout texte généré est refusé s'il contient une technologie
   du vocabulaire ci-dessous absente du CV maître, ou un chiffre inconnu. Le texte est alors
   régénéré avec la liste des fautes ; en dernier recours, on retombe sur un texte sûr.

Le vocabulaire est volontairement large mais pas infini : complète `TECH_VOCAB` si tu
vois passer un mot technique qui échappe au contrôle.
"""

from __future__ import annotations

import re

from ..textutils import norm

# nom canonique -> variantes (déjà normalisées : minuscules, sans accents)
TECH_VOCAB: dict[str, tuple[str, ...]] = {
    # Langages
    "python": ("python",), "java": ("java",), "javascript": ("javascript", "js", "ecmascript"),
    "typescript": ("typescript",), "php": ("php",), "c#": ("c#",), "c++": ("c++",),
    "go": ("golang",), "rust": ("rust",), "kotlin": ("kotlin",), "swift": ("swift",),
    "ruby": ("ruby", "ruby on rails", "rails"), "scala": ("scala",), "perl": ("perl",),
    "bash": ("bash",), "sql": ("sql",), "html": ("html", "html5"), "css": ("css", "css3"),
    "sass": ("sass", "scss"),
    # Front
    "react": ("react", "reactjs", "react.js", "react native"), "angular": ("angular", "angularjs"),
    "vue": ("vue.js", "vuejs", "vue js"), "svelte": ("svelte",), "nextjs": ("next.js", "nextjs", "next js"),
    "nuxt": ("nuxt", "nuxt.js"), "jquery": ("jquery",), "bootstrap": ("bootstrap",),
    "tailwind": ("tailwind", "tailwindcss"), "webpack": ("webpack",),
    # Back / frameworks
    "node": ("node.js", "nodejs", "node js"), "express": ("express.js", "expressjs"),
    "nestjs": ("nestjs", "nest.js"), "symfony": ("symfony",), "laravel": ("laravel",),
    "django": ("django",), "flask": ("flask",), "fastapi": ("fastapi",), "spring": ("spring", "spring boot"),
    "dotnet": (".net", "dotnet", "asp.net"), "wordpress": ("wordpress", "woocommerce"),
    "prestashop": ("prestashop",), "shopify": ("shopify",), "magento": ("magento",), "drupal": ("drupal",),
    "cms": ("cms",),
    # Données
    "mysql": ("mysql",), "postgresql": ("postgresql", "postgres"), "mongodb": ("mongodb", "mongo"),
    "sqlite": ("sqlite",), "oracle": ("oracle",), "redis": ("redis",), "elasticsearch": ("elasticsearch",),
    "firebase": ("firebase",), "orm": ("orm", "doctrine", "hibernate", "eloquent"),
    # API / architecture
    "api": ("api", "apis"), "rest": ("restful", "rest api", "api rest"), "graphql": ("graphql",), "jwt": ("jwt", "oauth"),
    "microservices": ("microservices", "microservice"), "mvc": ("mvc",),
    # DevOps / cloud / outils
    "docker": ("docker",), "kubernetes": ("kubernetes", "k8s"), "aws": ("aws", "amazon web services"),
    "azure": ("azure",), "gcp": ("gcp", "google cloud"), "terraform": ("terraform",), "ansible": ("ansible",),
    "jenkins": ("jenkins",), "cicd": ("ci/cd", "cicd", "github actions", "gitlab ci"), "devops": ("devops",),
    "linux": ("linux", "unix"), "nginx": ("nginx", "apache"), "github": ("github", "gitlab", "bitbucket"),
    # Qualité / méthodes
    "agile": ("agile", "agiles", "scrum", "kanban"), "jira": ("jira", "confluence", "trello"),
    "tdd": ("tdd", "bdd"), "jest": ("jest", "cypress", "selenium", "junit", "phpunit", "playwright"),
    # Design
    "figma": ("figma", "adobe xd", "sketch"), "ux": ("ux", "ui/ux", "ui"),
    # Data / IA
    "ia": ("machine learning", "deep learning", "intelligence artificielle", "llm", "tensorflow", "pytorch",
           "pandas", "numpy", "scikit-learn", "data science", "chatgpt"),
    "bi": ("power bi", "tableau", "excel", "vba"),
    "erp": ("sap", "salesforce", "odoo"),
    "seo": ("seo", "google analytics"),
}


def _term_pattern(term: str) -> re.Pattern[str]:
    # Lookarounds plutôt que \b : fonctionne aussi pour « c++ », « c# » et « .net ».
    return re.compile(rf"(?<![a-z0-9_.]){re.escape(term)}(?![a-z0-9_+#])")


_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    canon: [_term_pattern(v) for v in variants] for canon, variants in TECH_VOCAB.items()
}


def find_tech_terms(text: str) -> set[str]:
    """Technologies (noms canoniques) du vocabulaire présentes dans le texte."""
    low = norm(text)
    return {canon for canon, patterns in _PATTERNS.items() if any(p.search(low) for p in patterns)}


def allowed_tech(*source_texts: str) -> set[str]:
    """Technologies autorisées = celles qui apparaissent dans le CV maître / le profil."""
    found: set[str] = set()
    for text in source_texts:
        found |= find_tech_terms(text)
    return found


def display_names(canons: set[str]) -> list[str]:
    return sorted(canons)


def tech_violations(text: str, allowed: set[str]) -> list[str]:
    """Technologies présentes dans `text` mais absentes de la liste autorisée."""
    return sorted(find_tech_terms(text) - allowed)


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def number_violations(text: str, reference: str) -> list[str]:
    """Chiffres du texte généré qui n'existent pas dans le CV maître (ex. « 3 ans », « +30 % »)."""
    known = set(_NUMBER.findall(reference))
    return sorted({n for n in _NUMBER.findall(text) if n not in known})


def redact_unknown_tech(text: str, allowed: set[str], placeholder: str = "[techno]") -> str:
    """Remplace dans l'offre toute technologie absente du CV maître (protection n°1).

    Insensible à la casse ; le reste du texte est conservé tel quel.
    """
    out = text
    for canon, variants in TECH_VOCAB.items():
        if canon in allowed:
            continue
        for variant in variants:
            out = re.sub(
                rf"(?<![A-Za-z0-9_.]){re.escape(variant)}(?![A-Za-z0-9_+#])",
                placeholder, out, flags=re.IGNORECASE,
            )
    return out


def check_text(text: str, allowed: set[str], reference: str) -> list[str]:
    """Liste lisible des problèmes de contenu (vide = texte conforme)."""
    problems: list[str] = []
    techs = tech_violations(text, allowed)
    if techs:
        problems.append("technologies absentes du CV maître : " + ", ".join(techs))
    numbers = number_violations(text, reference)
    if numbers:
        problems.append("chiffres absents du CV maître : " + ", ".join(numbers))
    if re.search(r"[\[\]{}]|\btechno\b|lorem", text, re.IGNORECASE):
        problems.append("placeholder ou crochets présents dans le texte")
    return problems
