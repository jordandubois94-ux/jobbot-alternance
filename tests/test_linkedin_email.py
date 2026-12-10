"""Source « linkedin_alertes » : offres extraites des e-mails d'alerte LinkedIn (IMAP simulé)."""

from email.message import EmailMessage

import pytest

from jobbot.scraping import SCRAPERS
from jobbot.scraping.linkedin_email import LinkedInEmailScraper, parse_alert_email
from jobbot.settings import ConfigError

SEP = "\n\n---------------------------------------------------------\n\n"
VIEW = "Voir l’offre d’emploi : https://www.linkedin.com/comm/jobs/view/{id}/?trackingId=abc%3D%3D&refId=x"

BODY = (
    "Votre alerte Emploi pour alternance développeur web (Paris)\n"
    "De nouvelles offres d’emploi correspondent à vos préférences.\n\n"
    "Alternance - Développeur Web H/F\nGlobex\nParis\n\nCette entreprise recrute activement\n"
    + VIEW.format(id="4400000001")
    + SEP
    + "Stage Développeur Full Stack\nInitech\nVille de Paris\nPostulez avec un CV et un profil\n"
    + VIEW.format(id="4400000002")
    + SEP
    + "Software developper\nHooli\nNanterre\n\n5 relations\n"
    + VIEW.format(id="4400000003")
    + SEP
    + "Voir toutes les offres d’emploi sur LinkedIn : https://www.linkedin.com/comm/jobs/search-results/?keywords=x\n\n"
    "----------------------------------------\n\nCet e-mail est destiné à Jane Doe\n"
)


def mail(body: str, msg_date: str = "Wed, 09 Dec 2026 08:52:36 +0000") -> bytes:
    msg = EmailMessage()
    msg["From"] = "LinkedIn <jobalerts-noreply@linkedin.com>"
    msg["Subject"] = "Globex recrute"
    msg["Date"] = msg_date
    msg.set_content(body)
    msg.add_alternative("<html><body>version html</body></html>", subtype="html")
    return msg.as_bytes()


def test_extraction_des_offres_dun_email():
    offers = parse_alert_email(BODY, "2026-12-09")
    assert [(o.title, o.company, o.location) for o in offers] == [
        ("Alternance - Développeur Web H/F", "Globex", "Paris"),
        ("Stage Développeur Full Stack", "Initech", "Ville de Paris"),
        ("Software developper", "Hooli", "Nanterre"),
    ]
    first = offers[0]
    assert first.url == "https://www.linkedin.com/jobs/view/4400000001/"
    assert first.source == "linkedin_alertes" and first.posted_at == "2026-12-09"
    assert any("description" in f for f in first.flags)


def test_email_sans_offre():
    assert parse_alert_email("Nous avons désactivé votre alerte Emploi.", "2026-12-09") == []


class FakeImap:
    def __init__(self, messages):
        self.messages = messages
        self.calls = []

    def login(self, user, password):
        self.calls.append(("login", user, password))
        return "OK", [b""]

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        return "OK", [b"1"]

    def search(self, charset, *criteria):
        self.calls.append(("search", criteria))
        return "OK", [b" ".join(str(i).encode() for i in range(1, len(self.messages) + 1))]

    def fetch(self, num, parts):
        self.calls.append(("fetch", num, parts))
        return "OK", [(b"1 (BODY[] {123}", self.messages[int(num) - 1])]

    def logout(self):
        self.calls.append(("logout",))


@pytest.fixture
def gmail_env(monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", "jane@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")


def test_lecture_imap_en_lecture_seule_et_dedoublonnage(gmail_env):
    imap = FakeImap([mail(BODY), mail(BODY)])            # même offre reçue dans 2 e-mails
    scraper = LinkedInEmailScraper({"days": 7}, imap_factory=lambda: imap)
    offers = list(scraper.search([], [], 10, lambda url: url.endswith("4400000003/")))
    assert [o.company for o in offers] == ["Globex", "Initech"]      # Hooli déjà connue
    assert ("login", "jane@example.com", "abcdefghijklmnop") in imap.calls   # espaces du mot de passe retirés
    assert ("select", "INBOX", True) in imap.calls
    search = next(c for c in imap.calls if c[0] == "search")[1]
    assert search[0] == "X-GM-RAW" and "jobalerts-noreply@linkedin.com" in search[1] and "newer_than:7d" in search[1]
    assert all(c[2] == "(BODY.PEEK[])" for c in imap.calls if c[0] == "fetch")   # ne marque pas comme lu
    assert imap.calls[-1] == ("logout",)


def test_limite_du_nombre_doffres(gmail_env):
    scraper = LinkedInEmailScraper({}, imap_factory=lambda: FakeImap([mail(BODY)]))
    assert len(list(scraper.search([], [], 2, lambda url: False))) == 2


def test_sans_identifiants_gmail(monkeypatch):
    monkeypatch.delenv("GMAIL_ADDRESS", raising=False)
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)
    with pytest.raises(ConfigError, match="mot de passe d'application"):
        list(LinkedInEmailScraper({}, imap_factory=lambda: FakeImap([])).search([], [], 10, lambda url: False))


def test_source_enregistree_pour_les_deux_pistes():
    scraper = SCRAPERS["linkedin_alertes"]({})
    assert scraper.supports("alternance") and scraper.supports("stage")


def test_offres_email_et_filtres_stricts():
    from jobbot.filtering import FilterConfig, evaluate
    offers = {o.company: o for o in parse_alert_email(BODY, "2026-12-09")}
    alt = FilterConfig.from_dict({"earliest_start": "2027-06-01", "accepted_rhythms": ["2s/1s"]}, kind="alternance")
    stage = FilterConfig.from_dict({"available_from": "2027-04-28", "available_until": "2027-06-18"}, kind="stage")
    assert evaluate(offers["Globex"], alt).accepted
    assert evaluate(offers["Initech"], stage).accepted
    assert not evaluate(offers["Hooli"], alt).accepted          # ni alternance ni stage dans le titre
