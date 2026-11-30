"""Filtrage strict et déterministe des offres (aucun appel LLM, aucun token consommé).

Principe : on ne rejette que sur un signal EXPLICITE dans l'annonce. Une information
absente (rythme, date de début…) ne rejette pas l'offre : elle est signalée dans
`flags` pour que tu la vérifies à l'étape de validation.

Ordre des contrôles : contrat -> école/CFA -> poste -> lieu -> niveau -> rythme -> début.
Le premier contrôle qui échoue donne la raison du rejet.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ..models import JobOffer
from ..textutils import norm

MONTHS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
    "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
}


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Rhythm:
    company: int
    school: int
    unit: str  # "w" = semaines, "d" = jours

    def __str__(self) -> str:
        suffix = "sem." if self.unit == "w" else "j"
        return f"{self.company}{suffix} entreprise / {self.school}{suffix} école"


def parse_rhythm_spec(spec: str) -> Rhythm:
    """'2s/1s' -> Rhythm(2, 1, 'w') ; '3j/2j' -> Rhythm(3, 2, 'd')."""
    match = re.fullmatch(r"\s*(\d+)\s*([sj])\s*/\s*(\d+)\s*([sj])\s*", spec.lower())
    if not match or match.group(2) != match.group(4):
        raise ValueError(f"Rythme invalide : {spec!r} (attendu par ex. '2s/1s')")
    return Rhythm(int(match.group(1)), int(match.group(3)), "w" if match.group(2) == "s" else "d")


@dataclass
class FilterConfig:
    earliest_start: date = date(2027, 6, 1)
    accepted_rhythms: tuple[Rhythm, ...] = (Rhythm(2, 1, "w"),)
    require_idf: bool = True
    strict_web: bool = False          # True : refuse aussi les « développeur » non explicitement web
    extra_title_exclude: tuple[str, ...] = ()
    extra_school_keywords: tuple[str, ...] = ()
    extra_places: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "FilterConfig":
        data = data or {}
        kwargs: dict[str, Any] = {}
        if data.get("earliest_start"):
            raw = data["earliest_start"]
            kwargs["earliest_start"] = raw if isinstance(raw, date) else date.fromisoformat(str(raw))
        if data.get("accepted_rhythms"):
            kwargs["accepted_rhythms"] = tuple(parse_rhythm_spec(s) for s in data["accepted_rhythms"])
        for key in ("require_idf", "strict_web"):
            if key in data:
                kwargs[key] = bool(data[key])
        for key in ("extra_title_exclude", "extra_school_keywords", "extra_places"):
            if data.get(key):
                kwargs[key] = tuple(norm(x) for x in data[key])
        return cls(**kwargs)


@dataclass
class Verdict:
    accepted: bool
    reasons: list[str] = field(default_factory=list)   # raisons de rejet (la 1re est la principale)
    flags: list[str] = field(default_factory=list)     # points d'attention (offre acceptée)
    rhythm: str = ""
    start_date: str = ""

    @property
    def reason(self) -> str:
        return self.reasons[0] if self.reasons else ""


# --------------------------------------------------------------------------
# 1. Contrat : on ne garde que l'alternance
# --------------------------------------------------------------------------
_ALT = re.compile(
    r"\b(?:alternan\w*|apprenti\w*|contrats? d'apprentissage|contrats? de professionnalisation|"
    r"professionnalisation|work[- ]?study|apprenticeship|apprentice)\b"
)
# « pas d'alternance » ou « apprentissage automatique » ne sont PAS des signaux d'alternance.
_ALT_NOISE = re.compile(
    r"\b(?:pas|sans|hors|ni)\s+(?:de\s+)?(?:l')?(?:alternance|apprentissage)\b|"
    r"apprentissage\s+(?:automatique|profond|statistique|supervise|non supervise|par renforcement)"
)
_STAGE_TITLE = re.compile(r"\b(?:stage|stagiaire|internship|intern)\b")
_STAGE_CONTRACT = re.compile(r"\b(?:stage|stagiaire)\b")     # libellé français de la source
_STAGE_TEXT = re.compile(r"\bstage de \d")                   # « stage de 6 mois »
_CDI = re.compile(r"\bcdi\b|duree indeterminee|\bpermanent\b")
_CDD = re.compile(
    r"\bcdd\b|duree determinee|fixed[- ]term|\binterim\b|\bintermittent\b|\bfreelance\b|"
    r"\bindependant\b|\bcontractor\b|\btemporary\b"
)


def _alt(text: str) -> bool:
    return bool(_ALT.search(_ALT_NOISE.sub(" ", text)))


def check_contract(offer: JobOffer) -> tuple[str | None, list[str]]:
    """Retourne (raison_de_rejet | None, flags)."""
    title, contract = norm(offer.title), norm(offer.contract)
    head = f"{title} {contract}"
    if _alt(head):
        return None, []
    if _STAGE_TITLE.search(title) or _STAGE_CONTRACT.search(contract) or _STAGE_TEXT.search(norm(offer.description)[:600]):
        return "stage (pas une alternance)", []
    if _CDI.search(head):
        return "CDI", []
    if _CDD.search(head):
        return "CDD / intérim / freelance", []
    if _alt(norm(offer.description)):
        return None, ["alternance repérée seulement dans la description"]
    return "contrat non identifié comme alternance", []


# --------------------------------------------------------------------------
# 2. Annonces d'écoles / CFA
# --------------------------------------------------------------------------
_SCHOOL_NAME = re.compile(
    r"\b(?:ecoles?|schools?|cfa|cfai|campus|universite|university|iut|lycee|academie|academy|"
    r"institut superieur|institut de formation|centre de formation|organisme de formation|"
    r"formation|business school|efrei|epitech|epita|esgi|3il|ynov|supinfo|simplon|openclassrooms|"
    r"digital campus|studi|ifocop|aftec|ipssi|isitech|igensia|ionis|cesi|mbway|hetic|istec|eemi|"
    r"my digital school|wild code school|le wagon|ironhack|ensitech|iscod|gobelins|efficom|iscom|esupcom)\b"
)
_SCHOOL_TITLE = re.compile(r"^(?:bachelor|formation|mastere|licence|bts|titre)\b|\bformation\b")
_SCHOOL_STRONG = re.compile(
    r"\bnotre (?:ecole|cfa|campus|etablissement)\b|"
    r"\btrouver (?:votre|une) entreprise (?:d'accueil|partenaire)\b|"
    r"\bentreprises? d'accueil\b|\badmissions?\b|\brncp\b|"
    r"\bcertification (?:professionnelle|enregistree)\b|"
    r"\bvous accompagn\w+ (?:dans|pour) (?:la |votre )?recherche\b|"
    r"\bformation (?:gratuite|remuneree|diplomante|certifiante)\b|\beligible au cpf\b|\bcpf\b"
)
_SCHOOL_WEAK = re.compile(
    r"\bbachelor\b|\bcursus\b|\bdiplome (?:d'etat|reconnu|bac)|\bformation (?:en|par) alternance\b|"
    r"\bcampus\b|\bsession de rentree\b|\bobtenir (?:un|le) (?:diplome|titre)\b"
)


def check_school(offer: JobOffer, cfg: FilterConfig) -> str | None:
    company = norm(offer.company)
    if _SCHOOL_NAME.search(company) or any(k in company for k in cfg.extra_school_keywords):
        return f"annonce d'école / CFA ({offer.company})"
    if _SCHOOL_TITLE.search(norm(offer.title)):
        return "annonce de formation (intitulé)"
    desc = norm(offer.description)[:3000]
    if _SCHOOL_STRONG.search(desc):
        return "annonce d'école / CFA (texte de l'annonce)"
    if len(set(_SCHOOL_WEAK.findall(desc))) >= 2:
        return "annonce d'école / CFA (plusieurs indices)"
    return None


# --------------------------------------------------------------------------
# 3. Poste : développeur web / full-stack
# --------------------------------------------------------------------------
_WEB_STRONG = re.compile(
    r"\b(?:full ?-?stack|front ?-?end|back ?-?end|web|integrateur|php|javascript|typescript|"
    r"react|vue|angular|symfony|laravel|node|wordpress|html|css)\b"
)
_DEV_GENERIC = re.compile(
    r"\b(?:developpeu\w+|developer|developers|dev|software|logiciel|programmeu\w+|"
    r"ingenieur (?:logiciel|developpement|etudes? et developpement))\b"
)
# Exclusions « dures » : jamais ce poste, même avec « web » dans le titre.
_TITLE_EXCLUDE_HARD = re.compile(
    r"\b(?:designer|graphiste|business (?:developer|development|analyst)|"
    r"developpement (?:commercial|des affaires|durable)|marketing|commercial\w*|community manager|seo|"
    r"chef de projet|project manager|product owner|scrum master|rh|ressources humaines|comptab\w*|"
    r"juridique|achats?|testeur|qa|recette|data (?:scientist|engineer|analyst)|machine learning|"
    r"intelligence artificielle|support|helpdesk|technicien)\b"
)
# Exclusions « souples » : ignorées si le titre contient clairement du web (ex. « web et mobile »).
_TITLE_EXCLUDE_SOFT = re.compile(
    r"\b(?:devops|cloud|cyber\w*|securite|reseaux?|systemes?|sysadmin|administrateur|infrastructure|"
    r"sap|salesforce|abap|cobol|mainframe|mobile|ios|android|unity|jeux? video|embarque|electronique|"
    r"robotique|bi|power bi|etl|dba|llm|ia generative|ia)\b"
)


def check_role(offer: JobOffer, cfg: FilterConfig) -> tuple[str | None, list[str]]:
    title = norm(offer.title)
    if _TITLE_EXCLUDE_HARD.search(title) or any(k in title for k in cfg.extra_title_exclude):
        return f"poste hors cible ({offer.title})", []
    strong = bool(_WEB_STRONG.search(title))
    if not strong and _TITLE_EXCLUDE_SOFT.search(title):
        return f"poste hors cible ({offer.title})", []
    if strong:
        return None, []
    if _DEV_GENERIC.search(title):
        if cfg.strict_web:
            return f"développeur non explicitement web ({offer.title})", []
        return None, ["poste de développeur non explicitement web"]
    head = norm(offer.description)[:500]
    if _WEB_STRONG.search(head) or _DEV_GENERIC.search(head):
        return None, ["intitulé générique : poste de dev déduit de la description"]
    return f"intitulé hors cible ({offer.title})", []


# --------------------------------------------------------------------------
# 4. Lieu : Île-de-France
# --------------------------------------------------------------------------
_IDF_CITIES = (
    "paris", "boulogne-billancourt", "nanterre", "courbevoie", "puteaux", "la defense", "issy-les-moulineaux",
    "levallois-perret", "neuilly-sur-seine", "clichy", "saint-denis", "saint-ouen", "montreuil", "vincennes",
    "creteil", "ivry-sur-seine", "villejuif", "vitry-sur-seine", "le kremlin-bicetre", "gentilly", "montrouge",
    "malakoff", "vanves", "clamart", "meudon", "sevres", "saint-cloud", "suresnes", "rueil-malmaison",
    "colombes", "asnieres-sur-seine", "gennevilliers", "villeneuve-la-garenne", "aubervilliers", "pantin",
    "bagnolet", "noisy-le-grand", "marne-la-vallee", "champs-sur-marne", "massy", "palaiseau", "orsay",
    "saclay", "gif-sur-yvette", "les ulis", "antony", "bagneux", "chatillon", "fontenay-aux-roses",
    "versailles", "saint-quentin-en-yvelines", "guyancourt", "velizy-villacoublay", "velizy",
    "montigny-le-bretonneux", "cergy", "pontoise", "saint-germain-en-laye", "poissy", "evry",
    "courcouronnes", "corbeil-essonnes", "melun", "meaux", "roissy", "charenton-le-pont", "maisons-alfort",
    "alfortville", "saint-maur-des-fosses", "rungis", "orly", "arcueil", "cachan", "l'hay-les-roses",
    "choisy-le-roi", "thiais", "champigny-sur-marne", "nogent-sur-marne", "saint-mande", "bobigny",
    "rosny-sous-bois", "le bourget", "les lilas", "issy", "boulogne",
)
_IDF_DEPT = re.compile(r"\b(?:75|77|78|91|92|93|94|95)\d{3}\b|\((?:75|77|78|91|92|93|94|95)\)")
_IDF_WORDS = re.compile(
    r"ile-de-france|\bidf\b|grand paris|greater paris|region parisienne|hauts-de-seine|"
    r"seine-saint-denis|val-de-marne|val-d'oise|\bessonne\b|\byvelines\b|seine-et-marne"
)
_COUNTRY_ONLY = {"france", "france entiere", "toute la france", "remote", "teletravail", "full remote", "europe"}


def _is_idf(text: str, cfg: FilterConfig) -> bool:
    if _IDF_DEPT.search(text) or _IDF_WORDS.search(text):
        return True
    places = _IDF_CITIES + cfg.extra_places
    return any(re.search(rf"\b{re.escape(place)}\b", text) for place in places)


def check_location(offer: JobOffer, cfg: FilterConfig) -> tuple[str | None, list[str]]:
    if not cfg.require_idf:
        return None, []
    loc = norm(offer.location)
    desc = norm(offer.description)[:1500]
    if not loc:
        if _is_idf(desc, cfg):
            return None, ["lieu absent : Île-de-France repérée dans la description"]
        return None, ["lieu non précisé"]
    if _is_idf(loc, cfg):
        return None, []
    if loc in _COUNTRY_ONLY:
        if _is_idf(desc, cfg):
            return None, ["lieu « France » : Île-de-France repérée dans la description"]
        return f"lieu non situé en Île-de-France ({offer.location})", []
    return f"hors Île-de-France ({offer.location})", []


# --------------------------------------------------------------------------
# 5. Niveau : refuser ce qui est strictement réservé aux Bac+4 / Bac+5
# --------------------------------------------------------------------------
_BAC = re.compile(r"\bbac\s*\+\s*(\d)(?:\s*(?:a|/|-|ou|et|to)\s*(?:bac\s*\+\s*)?(\d))?")
_MASTER = re.compile(r"\b(?:master|mastere|msc|m1|m2)\b")
_MASTER_NOISE = re.compile(r"scrum master|master data|master page|master branch|master class|masterclass|webmaster")
_YEAR = re.compile(r"\b([345])\s*(?:e|eme|ieme)\s*annee\b")
_BACHELOR = re.compile(r"\b(?:licence|bachelor|l3)\b")


def required_levels(text: str) -> set[int]:
    """Niveaux d'études (en années après le bac) évoqués dans l'annonce."""
    levels: set[int] = set()
    for first, second in _BAC.findall(text):
        levels.add(int(first))
        if second:
            levels.add(int(second))
    cleaned = _MASTER_NOISE.sub(" ", text)
    for word in _MASTER.findall(cleaned):
        levels.add(4 if word == "m1" else 5)
    for digit in _YEAR.findall(text):
        levels.add(int(digit))
    if _BACHELOR.search(text):
        levels.add(3)
    return levels


def check_level(offer: JobOffer) -> str | None:
    text = norm(f"{offer.title} {offer.description}")
    levels = required_levels(text)
    if levels and min(levels) >= 4:
        return f"réservé aux Bac+{min(levels)} et plus"
    return None


# --------------------------------------------------------------------------
# 6. Rythme d'alternance
# --------------------------------------------------------------------------
_UNIT = r"(?:\s*(?:jours?|semaines?|sem\b\.?)|[js](?![a-z0-9']))"
_RHYTHM = re.compile(rf"(?P<a>\d{{1,2}})(?P<ua>{_UNIT})(?P<mid>[^\d]{{0,50}}?)(?P<b>\d{{1,2}})(?P<ub>{_UNIT})")
_RHYTHM_CONTEXT = re.compile(r"rythme|alternance|ecole|cours|formation|cfa|entreprise|centre")
_RHYTHM_NOISE = re.compile(r"teletravail|remote|domicile|bureau|sur site|presentiel|hybride|home office|flex")
_SCHOOL_WORDS = re.compile(r"ecole|cours|formation|cfa|centre")
_BARE_2_1 = re.compile(r"\brythme\s*(?:d'alternance\s*)?:?\s*2\s*/\s*1\b")


def _unit_kind(unit: str) -> str:
    return "d" if unit.strip().startswith("j") else "w"


def find_rhythms(text: str) -> list[Rhythm]:
    found: list[Rhythm] = []
    for m in _RHYTHM.finditer(text):
        kind_a, kind_b = _unit_kind(m.group("ua")), _unit_kind(m.group("ub"))
        if kind_a != kind_b:
            continue
        window = text[max(0, m.start() - 80): m.end() + 80]
        mid = m.group("mid")
        if not _RHYTHM_CONTEXT.search(window) or _RHYTHM_NOISE.search(mid):
            continue
        company, school = int(m.group("a")), int(m.group("b"))
        after = text[m.end(): m.end() + 25]
        # « 1 semaine en cours / 2 semaines en entreprise » : l'ordre est inversé.
        if (_SCHOOL_WORDS.search(mid) and "entreprise" not in mid) or (
            "entreprise" in after and "entreprise" not in mid and not _SCHOOL_WORDS.search(after)
        ):
            company, school = school, company
        if company and school:
            found.append(Rhythm(company, school, kind_a))
    return found


def check_rhythm(offer: JobOffer, cfg: FilterConfig) -> tuple[str, str | None]:
    """Retourne (rythme_détecté, raison_de_rejet | None)."""
    text = norm(f"{offer.title} {offer.description}")
    found = find_rhythms(text)
    if found:
        accepted = [r for r in found if r in cfg.accepted_rhythms]
        if accepted:
            return str(accepted[0]), None
        return str(found[0]), f"rythme incompatible ({found[0]})"
    if _BARE_2_1.search(text) and Rhythm(2, 1, "w") in cfg.accepted_rhythms:
        return str(Rhythm(2, 1, "w")), None
    return "", None


# --------------------------------------------------------------------------
# 7. Date de début
# --------------------------------------------------------------------------
_MONTH_YEAR = re.compile(
    r"\b(janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre)\s+(?:de\s+)?(20\d\d)\b"
)
_NUM_DATE = re.compile(r"\b(?:(\d{1,2})/)?(0?[1-9]|1[0-2])/(20\d\d)\b")
_RENTREE = re.compile(r"\brentree\s+(?:universitaire\s+|scolaire\s+)?(20\d\d)\b")
_START_KW = re.compile(
    r"debut|demarrage|a partir|a compter|prise de poste|disponib\w+|start|commenc\w+|integr\w+|rentree|des le|pour le"
)
_ASAP = re.compile(r"\b(?:asap|des que possible|immediat\w*)\b")


def find_start_dates(title: str, description: str) -> list[date]:
    """Dates de début explicites : toute date du titre, ou date précédée d'un mot-clé de début."""
    dates: list[date] = []

    def collect(text: str, need_keyword: bool) -> None:
        for m in _MONTH_YEAR.finditer(text):
            if need_keyword and not _START_KW.search(text[max(0, m.start() - 60): m.start()]):
                continue
            dates.append(date(int(m.group(2)), MONTHS[m.group(1)], 1))
        for m in _NUM_DATE.finditer(text):
            if need_keyword and not _START_KW.search(text[max(0, m.start() - 60): m.start()]):
                continue
            try:
                dates.append(date(int(m.group(3)), int(m.group(2)), int(m.group(1) or 1)))
            except ValueError:
                continue
        for m in _RENTREE.finditer(text):
            dates.append(date(int(m.group(1)), 9, 1))

    collect(title, need_keyword=False)
    collect(description, need_keyword=True)
    return dates


def check_start(offer: JobOffer, cfg: FilterConfig) -> tuple[str, str | None]:
    """Retourne (date_de_début_ISO, raison_de_rejet | None)."""
    title, desc = norm(offer.title), norm(offer.description)
    dates = find_start_dates(title, desc)
    if dates:
        latest = max(dates)
        if latest < cfg.earliest_start:
            return latest.isoformat(), f"début trop tôt ({latest.strftime('%m/%Y')})"
        return latest.isoformat(), None
    for m in _ASAP.finditer(desc):
        if _START_KW.search(desc[max(0, m.start() - 40): m.start()]):
            return "", "démarrage immédiat demandé"
    return "", None


# --------------------------------------------------------------------------
# Point d'entrée
# --------------------------------------------------------------------------
def evaluate(offer: JobOffer, cfg: FilterConfig | None = None) -> Verdict:
    cfg = cfg or FilterConfig()
    flags: list[str] = []

    reason, extra = check_contract(offer)
    if reason:
        return Verdict(False, [reason])
    flags += extra

    reason = check_school(offer, cfg)
    if reason:
        return Verdict(False, [reason])

    reason, extra = check_role(offer, cfg)
    if reason:
        return Verdict(False, [reason])
    flags += extra

    reason, extra = check_location(offer, cfg)
    if reason:
        return Verdict(False, [reason])
    flags += extra

    reason = check_level(offer)
    if reason:
        return Verdict(False, [reason])

    rhythm, reason = check_rhythm(offer, cfg)
    if reason:
        return Verdict(False, [reason], rhythm=rhythm)
    if not rhythm:
        flags.append("rythme non précisé : à vérifier")

    start, reason = check_start(offer, cfg)
    if reason:
        return Verdict(False, [reason], rhythm=rhythm, start_date=start)
    if not start:
        flags.append("date de début non précisée : à vérifier")

    return Verdict(True, [], flags, rhythm, start)
