# jobbot — offres du jour + lettres de motivation

Petit bot Python qui, chaque jour, cherche les **nouvelles offres de développeur web / full-stack** en Île-de-France
et écrit une **lettre de motivation adaptée** pour chacune. Deux pistes :

* **Alternance** : 3e année (Bac+3), à partir de **septembre 2027**, rythme **2 semaines en entreprise / 1 semaine en cours** ;
* **Stage** : du **28 avril au 18 juin 2027**.

Le bot **ne touche pas au CV** et **n'envoie rien** : tu postules toi-même, avec ton CV habituel et la lettre préparée.

```
python -m jobbot
  1. cherche   France Travail, La bonne alternance, alertes LinkedIn (Gmail), HelloWork -> offres jamais vues + filtres
  2. écrit     une lettre par offre retenue (PDF 1 page + texte à copier)
  3. ouvre     outputs\AAAA-MM-JJ\recap.html : une carte par offre, avec le lien pour postuler
```

## Installation (PowerShell, Windows)

```powershell
cd .\job-application-agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # si bloqué : Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
pip install -r requirements.txt
playwright install chromium

Copy-Item .env.example .env           # puis remplis LLM_API_KEY et les clés des sources (notepad .env)
Copy-Item .\profile.example.yaml .\profile.yaml    # sauf si tu as déjà ton profile.yaml

python -m jobbot models               # vérifie la clé API et les modèles
```

## Sources d'offres

| Source | Pistes | Accès |
|---|---|---|
| **France Travail** (API officielle « Offres d'emploi v2 ») | alternance | gratuit : crée une application sur [francetravail.io](https://francetravail.io), abonne-la à « Offres d'emploi v2 », copie `FRANCE_TRAVAIL_CLIENT_ID` et `FRANCE_TRAVAIL_CLIENT_SECRET` dans `.env` |
| **La bonne alternance** (API officielle de l'État, regroupe LBA + France Travail + partenaires) | alternance | gratuit : compte sur [api.apprentissage.beta.gouv.fr](https://api.apprentissage.beta.gouv.fr/fr/compte/profil), génère une clé, copie-la dans `LBA_API_KEY` |
| **Alertes LinkedIn** (e-mails reçus dans Gmail) | alternance + stage | crée tes alertes sur LinkedIn (voir ci-dessous), puis `GMAIL_ADDRESS` et `GMAIL_APP_PASSWORD` dans `.env` |
| **HelloWork** (pages publiques) | alternance + stage | aucune clé |

### Alertes LinkedIn par e-mail

1. Sur LinkedIn, fais une recherche (ex. « alternance développeur web », lieu « Île-de-France ») puis active
   **Créer une alerte**, fréquence **tous les jours**, envoi **par e-mail**. Fais-en une autre pour « stage développeur web ».
2. Sur ton compte Google, active la **validation en 2 étapes**, puis crée un **mot de passe d'application** sur
   https://myaccount.google.com/apppasswords (nom : jobbot).
3. Dans `.env` : `GMAIL_ADDRESS=ton.adresse@gmail.com` et `GMAIL_APP_PASSWORD=` les 16 lettres données par Google.

Le bot lit les e-mails LinkedIn des 14 derniers jours (`sites.linkedin_alertes.days`) **en lecture seule** : rien n'est
supprimé ni marqué comme lu. L'e-mail ne donne que le titre, l'entreprise et le lieu : une offre dont le titre ne dit ni
« alternance » ni « stage » est écartée, et la lettre est moins ciblée (point d'attention « lis l'offre sur LinkedIn »).
Le mot de passe d'application se révoque à tout moment sur la même page Google.

Sans clé, une source API est simplement ignorée (message « source ignorée »). Une même offre publiée sur plusieurs
sources n'apparaît qu'une fois (même entreprise + même intitulé). Réglages par source : `sites:` dans `config/search.yaml`.

## Utilisation au quotidien

```powershell
python -m jobbot                      # cherche + écrit les lettres + ouvre la page récap du jour
```

Dans la page récap, pour chaque offre :

1. **Postuler** ouvre l'annonce (ou le formulaire de candidature) ;
2. joins ton CV et **Lettre PDF**, ou colle le texte avec **Copier la lettre** ;
3. vérifie les **points d'attention** affichés en orange (ex. « date de début non précisée ») ;
4. une fois envoyée : `python -m jobbot envoyee 03` (03 = numéro de l'offre). La carte passe en « Envoyée ».

Tu peux relancer `python -m jobbot` plusieurs fois dans la journée : les nouvelles offres s'ajoutent à la page du jour.
Une offre déjà vue ne revient jamais, même si tu ne l'as pas envoyée (elle reste sur la page de son jour).

| Commande | Rôle |
|---|---|
| `python -m jobbot` (ou `run`) `[--no-open] [--no-ai] [--limit N] [--sources ...] [--track stage]` | Tout enchaîner. `--no-ai` : lettre modèle, sans LLM. |
| `search [--dry-run] [--recheck] [--sources francetravail,labonnealternance,linkedin_alertes,hellowork] [--max 40] [--track alternance\|stage]` | Recherche seule. `--dry-run` : affiche sans rien mémoriser. `--recheck` : réexamine les offres déjà vues. |
| `letters [--limit N] [--no-ai] [--no-open]` | Écrit les lettres des offres retenues, puis met à jour la page récap. |
| `add <url> [--kind alternance\|stage] [--force]` | Ajoute une offre trouvée à la main (puis `letters`). |
| `envoyee <NN> [--jour AAAA-MM-JJ]` | Marque une offre comme envoyée (`3` ou `03` = dossier `03_…` ; cherché aujourd'hui, puis les jours précédents). |
| `status [--status ready\|sent\|...]` | Liste des offres mémorisées. |
| `models` | Modèles LLM disponibles chez ton fournisseur. |

Les options de `run` (`--no-open`…) demandent d'écrire `run` : `python -m jobbot run --no-open`.
Option globale : `python -m jobbot -v ...` affiche les détails techniques (utile si un site ne renvoie rien).

Statuts : `rejected` (écartée par les filtres), `kept` (retenue, lettre à écrire), `ready` (lettre prête),
`sent` (envoyée), `failed` (la lettre n'a pas pu être produite : elle est retentée automatiquement au lancement suivant).

## Ce qui est produit

```
outputs\2026-12-10\
├── recap.html                              page du jour (s'ouvre dans le navigateur)
├── 01_globex_developpeur-web\
│   ├── Lettre_Motivation_Dubois_Jordan.pdf lettre 1 page A4, à joindre
│   ├── Lettre_Motivation_Dubois_Jordan.txt même lettre, à coller dans un formulaire
│   ├── infos_offre.txt                     URL, lieu, début, points d'attention, extrait de l'annonce
│   └── offre.json                          données de l'offre
└── 02_...
```

## Filtrage strict

Les règles (`jobbot/filtering/rules.py`) ne rejettent une offre que sur un **signal explicite** de l'annonce. Une
information absente devient un *point d'attention* affiché dans la page récap.

| Règle | Alternance : rejeté si… | Stage : rejeté si… |
|---|---|---|
| Contrat | stage, CDI, CDD/intérim/freelance, ou contrat non identifié | alternance, CDI, CDD, ou contrat non identifié |
| École / CFA | annonce d'école ou de CFA | idem |
| Poste | hors développement web | idem |
| Lieu | hors Île-de-France | idem |
| Niveau | réservé aux Bac+4 / Bac+5 | idem, + stage de fin d'études |
| Rythme / durée | rythme explicite autre que 2 sem. / 1 sem. | durée > `max_duration_months` (3 mois) |
| Début | date explicite avant juin 2027 ou « démarrage immédiat » | début hors de ta période de disponibilité |

Tout se règle dans `config/search.yaml` (requêtes, sites, rythmes, dates, `stage: enabled: false` pour couper la piste stage).

## La lettre, sans invention

* **Faits** : la lettre s'appuie uniquement sur `profile.yaml` (`education`, `experience`, `projects`, `skills`…).
  `resumes/resume_master.md` ne sert que de secours si ces sections manquent. Le ton suit `voice_notes`.
* **Format** : 3 paragraphes courts en français simple ; en-tête, objet, date et formule de politesse sont ajoutés par le code.
* **Garde-fou** (`documents/guard.py`) : les technologies de l'offre absentes de ton profil sont masquées avant l'envoi
  au LLM ; un texte qui cite une techno ou un chiffre inconnu est refusé puis régénéré ; en dernier recours, le bot
  utilise ton modèle `config/lettre_modele.txt` (alternance) ou `config/lettre_modele_stage.txt` (stage),
  et l'indique en point d'attention.
* Si un mot technique passe entre les mailles, ajoute-le à `TECH_VOCAB` dans `guard.py`.

## LLM (Groq par défaut)

* Variables `.env` : `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_FALLBACK_MODELS`, `LLM_TPM_LIMIT`, `LLM_MAX_WAIT`.
* En cas de 429, le bot attend si c'est raisonnable, sinon passe au modèle de secours. Sans clé, il utilise le modèle de lettre.

## Arborescence

```
job-application-agent/
├── .env.example            variables d'environnement (copie -> .env, jamais commité)
├── profile.example.yaml    modèle de profil (ton vrai profile.yaml reste local)
├── config/
│   ├── search.yaml         requêtes, sites, filtres, section stage
│   ├── lettre_modele.txt   lettre de secours alternance ({company}, {title})
│   └── lettre_modele_stage.txt
├── data/jobbot.db          mémoire des offres vues (ignorée par Git)
├── outputs/AAAA-MM-JJ/     lettres et page récap du jour (ignorées par Git)
├── jobbot/
│   ├── cli.py              commandes
│   ├── pipeline.py         recherche -> lettres
│   ├── scraping/           francetravail, labonnealternance (API), linkedin_email (alertes Gmail), hellowork, linkedin
│   ├── filtering/rules.py  filtres stricts
│   ├── tracks.py           pistes alternance / stage
│   ├── storage.py          mémoire SQLite
│   ├── llm.py              client LLM (429, modèles de secours)
│   └── documents/          cover_letter.py, guard.py, pdf.py, bundle.py, recap.py, cv_source.py
└── tests/                  pytest
```

## À savoir

* **Les sites changent.** Si LinkedIn ou HelloWork ne renvoient rien : `python -m jobbot -v search --sources hellowork --dry-run`,
  ouvre l'URL affichée, corrige les filtres de l'URL dans `config/search.yaml` (`sites.<site>.search_url`).
* **Welcome to the Jungle n'est plus interrogé** : le site bloque les robots (pare-feu, `robots.txt`). Beaucoup de ses offres
  d'alternance remontent quand même via La bonne alternance et France Travail ; sinon, postule directement sur WTTJ.
* **HelloWork** interdit lui aussi les robots dans son `robots.txt` et peut bloquer ton adresse IP si le volume est trop
  important. Garde `max_results_per_source` raisonnable, ou retire-le de `sources:`.
* **L'ancienne lecture directe de LinkedIn** (`linkedin`) est toujours disponible (`--sources linkedin`) mais n'est plus
  utilisée par défaut : LinkedIn l'interdit et la bloque vite (erreur 429).
* **Calendrier 2027.** Beaucoup d'alternances de septembre 2027 sont publiées à partir de début 2027 : peu de résultats
  avant, c'est normal. Lance `python -m jobbot` chaque jour.
* **Ancienne version.** Les statuts de l'ancienne base (`generated`, `applied`, `skipped`) sont convertis automatiquement.
  Les anciens dossiers `outputs/candidatures/` et `.playwright_session/` ne servent plus : tu peux les supprimer.
* **Tests** : `pip install -r requirements-dev.txt` puis `python -m pytest -q`.
