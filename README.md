# jobbot — agent de recherche d'alternance / de stage et de candidature

Bot Python qui automatise, sur **deux pistes**, la recherche d'un poste de **développeur web / full-stack** en Île-de-France :

* **Alternance** : 3e année (Bac+3), à partir de **septembre 2027**, rythme **2 semaines en entreprise / 1 semaine en cours** ;
* **Stage** : du **28 avril au 18 juin 2027**.

Il fonctionne en 4 étapes, avec **une validation humaine obligatoire avant tout envoi**.

```
 1. SEARCH     scraping (WTTJ, HelloWork, LinkedIn) + filtrage strict + mémoire anti-doublons
 2. GENERATE   dossier par offre : CV 1 page A4 + lettre 1 page A4 + récapitulatif
 3. VALIDATE   les 2 PDF s'ouvrent dans le navigateur, tu réponds o / n dans le terminal
 4. APPLY      session persistante, clic « Postuler », formulaires/ATS remplis, PDF joints, envoi
```

## Installation (PowerShell, Windows)

```powershell
cd .\job-application-agent
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # si bloqué : Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
python -m pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium

Copy-Item .env.example .env           # puis remplis LLM_API_KEY (notepad .env)
Copy-Item .\profile.example.yaml .\profile.yaml    # sauf si tu as déjà ton profile.yaml
# place ton CV maître Markdown dans resumes\resume_master.md

python -m jobbot models               # vérifie la clé API et les identifiants de modèles
```

## Utilisation

```powershell
python -m jobbot search               # étape 1 : cherche, filtre, mémorise
python -m jobbot generate             # étape 2 : crée CV + lettre pour chaque offre retenue
python -m jobbot apply --no-submit    # étapes 3+4 en MODE TEST : remplit tout, n'envoie RIEN
python -m jobbot apply                # étapes 3+4 pour de vrai
python -m jobbot run                  # enchaîne tout (search -> generate -> apply)
```

| Commande | Rôle |
|---|---|
| `search [--track alternance\|stage] [--sources wttj,hellowork,linkedin] [--max 40] [--dry-run] [--recheck] [--no-ai]` | Étape 1, sur toutes les pistes actives (ou seulement celle de `--track`). `--dry-run` : affiche sans rien mémoriser. `--recheck` : réexamine les offres déjà vues (après avoir changé les règles). |
| `generate [--limit N] [--no-ai]` | Étape 2. `--no-ai` : CV maître inchangé + lettre `config\lettre_modele.txt`. |
| `apply [--folder 03] [--limit N] [--no-submit] [--no-ai]` | Étapes 3 + 4. `--folder` accepte un chemin, un nom ou un préfixe (`03`) et fonctionne aussi avec les dossiers de l'ancien projet. |
| `add <url> [--kind alternance\|stage] [--force]` | Ajoute une offre à la main (ex. un lien LinkedIn) et lui applique les mêmes filtres. Sans `--kind`, elle est essayée sur chaque piste. |
| `status [--status kept]` | Liste les offres mémorisées, leur piste (`alter.` / `stage`) et leur statut. |
| `models` | Liste les modèles LLM disponibles chez ton fournisseur. |
| `login linkedin` | Connexion manuelle unique à LinkedIn (la session est mémorisée). |

Option globale : `python -m jobbot -v <commande>` affiche les détails techniques (utile si un site ne renvoie rien).

**Conseil pour les premiers essais :** `search --dry-run`, puis `generate`, puis `apply --no-submit` sur une offre.
Tu vois ce que le bot remplit sans rien envoyer.

## Arborescence

```
job-application-agent/
├── .env.example            modèle des variables d'environnement (copie -> .env, jamais commité)
├── .gitignore              exclut .env, profile.yaml, CV, sessions de navigateur, outputs, base de données
├── README.md
├── requirements.txt        dépendances d'exécution
├── requirements-dev.txt    + pytest
├── profile.example.yaml    modèle de ton profil (ton vrai profile.yaml reste local)
├── config/
│   ├── search.yaml         requêtes, lieux, sites, règles de filtrage, section `stage:` (rien de personnel)
│   ├── lettre_modele.txt   lettre de secours ALTERNANCE en 3 paragraphes ({company}, {title})
│   └── lettre_modele_stage.txt  lettre de secours STAGE
├── resumes/                CV Markdown de secours (resume_master.md) — ignoré par Git
├── data/                   base SQLite des offres vues (jobbot.db) — ignoré par Git
├── outputs/candidatures/   un dossier par offre : CV, lettre, infos — ignoré par Git
├── jobbot/
│   ├── settings.py         configuration : chemins + variables d'environnement
│   ├── profile.py          lecture de profile.yaml
│   ├── models.py           JobOffer
│   ├── storage.py          mémoire SQLite (anti-doublons, statuts)
│   ├── textutils.py        normalisation de texte, clés d'URL, dates en français
│   ├── llm.py              client LLM : 429/TPM, reasoning_effort, modèles de secours
│   ├── tracks.py           pistes de recherche (alternance, stage) lues dans search.yaml
│   ├── pipeline.py         orchestration des 4 étapes
│   ├── cli.py              commandes
│   ├── scraping/           ÉTAPE 1a — wttj.py, hellowork.py, linkedin.py, common.py, base.py
│   ├── filtering/          ÉTAPE 1b — rules.py (règles strictes), ai_review.py (veto IA)
│   ├── documents/          ÉTAPE 2  — cv_source.py (CV depuis profile.yaml), resume.py, cover_letter.py, guard.py, pdf.py, bundle.py
│   └── submission/         ÉTAPES 3+4 — review.py, linkedin_auth.py, forms.py, applier.py, browser.py
└── tests/                  170+ tests (filtrage, pistes, LLM, PDF, formulaires, dépôt de bout en bout)
```

## Étape 1 — filtrage strict

Les règles (`jobbot/filtering/rules.py`) ne rejettent que sur un **signal explicite** de l'annonce. Une information
absente n'est pas un motif de rejet : elle devient un *point d'attention* affiché à l'étape de validation.

| Règle | Rejeté si… |
|---|---|
| Contrat | stage, CDI, CDD/intérim/freelance, ou contrat non identifié comme alternance |
| École / CFA | nom d'entreprise d'école, intitulé de formation, ou texte typique d'une annonce de CFA |
| Poste | hors développement web (data, devops, chef de projet, commercial, design…) |
| Lieu | hors Île-de-France |
| Niveau | strictement réservé aux Bac+4 / Bac+5 (« Bac+3 à Bac+5 » reste accepté) |
| Rythme | rythme explicite autre que 2 sem. / 1 sem. (3j/2j, 4j/1j, 1s/1s…) |
| Début | date de début explicite avant juin 2027, ou « démarrage immédiat » |

Tout se règle dans `config/search.yaml` (rythmes acceptés, date la plus tôt, mode `strict_web`, listes d'exclusions…).

### Piste stage

La section `stage:` de `config/search.yaml` a ses propres requêtes et URL de recherche (filtre « stage » de WTTJ, de HelloWork,
et `f_JT=I` sur LinkedIn). Les lieux et les réglages communs sont repris de la configuration générale. Contrat, école/CFA, poste,
lieu et niveau suivent les mêmes règles que pour l'alternance, puis :

| Règle | Rejeté si… |
|---|---|
| Contrat | alternance, CDI, CDD/intérim, ou contrat non identifié comme stage (« stage ou alternance » : gardé + point d'attention) |
| Fin d'études | stage de fin d'études / PFE (réservé aux Bac+5) |
| Durée | durée annoncée > `max_duration_months` (3 mois par défaut). Plus longue que ta période mais sous la limite : gardée, « à négocier » |
| Début | date explicite avant le mois de `available_from`, ou moins de 4 semaines avant `available_until`, ou « démarrage immédiat » |

Le rythme d'alternance n'est pas contrôlé pour un stage. Pour désactiver la piste : `stage: enabled: false`.
La mémoire est tenue **par piste** : une offre de stage rejetée par l'alternance (« pas une alternance ») est bien réexaminée
par la piste stage, mais une offre déjà retenue ou envoyée n'est jamais réévaluée.

Pour le stage, la section `internship_role` de `profile.yaml` remplace `target_role` : dates de début et de fin pour les
formulaires, objectif de recherche donné à l'IA pour l'accroche du CV et la lettre, objet « candidature pour un stage ».
Une contre-vérification par le LLM (`ai_review.py`) peut **refuser** une offre, jamais en accepter une, et uniquement si
elle cite un passage qui existe vraiment dans l'annonce.

## Étape 2 — CV et lettre, sans invention

* **Source du CV** : le CV est construit à partir de **`profile.yaml`** (sections `education`, `experience`, `projects`,
  `skills`, `languages`, `interests`). Le titre et l'accroche viennent de `target_role` pour l'alternance et de
  `internship_role` pour le stage. Modifie ces sections pour changer le CV. `resumes/resume_master.md` ne sert plus que de
  secours si `profile.yaml` ne contient ni `education` ni `experience`.
* **CV** : tout le CV maître est conservé (expériences, projets, compétences) sur **1 page A4**. Seule l'**accroche**
  (section « RÉSUMÉ PROFESSIONNEL ») est adaptée. La taille de police est ajustée automatiquement pour remplir la page
  sans déborder ; `pypdf` vérifie que le PDF fait bien 1 page.
* **Lettre** : 3 paragraphes courts, français simple, 1 page A4. Si le LLM échoue, `config/lettre_modele.txt` prend le relais.
* **Garde-fou anti-invention** (`documents/guard.py`), en trois couches :
  1. avant l'envoi au LLM, toute technologie de l'offre **absente de ton CV maître** est remplacée par `[techno]` ;
  2. les prompts listent les seules technologies autorisées ;
  3. le texte généré est refusé s'il contient une technologie ou un chiffre absent du CV maître ; il est régénéré
     avec la liste des fautes, puis, en dernier recours, remplacé par un texte sûr (accroche du CV maître / modèle de lettre).
* Si tu vois passer un mot technique que le contrôle n'a pas attrapé, ajoute-le à `TECH_VOCAB` dans `guard.py`.

Chaque dossier `outputs\candidatures\NN_Entreprise_Poste\` contient `CV_<Nom>_<Prénom>.pdf`,
`Lettre_Motivation_<Nom>_<Prénom>.pdf`, `infos_offre.txt` (dont les **points d'attention** à vérifier),
`offre.json`, le texte de la lettre et l'accroche utilisée.

## Étapes 3 et 4 — validation puis dépôt

1. Le bot affiche le récapitulatif de l'offre et ouvre le CV et la lettre dans Chromium.
2. Tu réponds : `o` (déposer), `n` (offre suivante) ou `q` (quitter).
3. Si `o` : session persistante `.playwright_session\`, connexion LinkedIn si besoin
   (`LINKEDIN_EMAIL` / `LINKEDIN_PASSWORD`, ou pause manuelle unique en cas de code/captcha), clics « Postuler »,
   création de compte Workday si besoin (`ATS_EMAIL` / `ATS_PASSWORD`), remplissage des formulaires depuis `profile.yaml`,
   PDF joints, vérification des champs obligatoires, capture `avant_envoi.png`, puis clic final « Envoyer ».

Le remplissage est d'abord **déterministe** (nom, e-mail, téléphone, ville…, cases de confidentialité cochées,
newsletters jamais cochées), puis le LLM ne traite que le reste, avec « SKIP » obligatoire si l'info n'est pas dans le profil.
Si le bot est bloqué (champ obligatoire inconnu, captcha, étape non reconnue), il **se met en pause** : tu termines à la
main, puis tu confirmes si la candidature est partie.

## Gestion du LLM (Groq par défaut)

* Variables : `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_FALLBACK_MODELS`, `LLM_TPM_LIMIT`, `LLM_MAX_WAIT`.
* **429** : le bot lit `retry-after`, attend si c'est raisonnable, sinon passe au modèle de secours. Un quota
  journalier épuisé met le modèle de côté pour la session.
* **Budget tokens/minute** : fenêtre glissante de 60 s qui fait patienter avant d'envoyer, au lieu de provoquer un 429.
  Règle `LLM_TPM_LIMIT` un peu sous la limite de ton offre.
* **`reasoning_effort="low"`** envoyé aux modèles `gpt-oss-*` et `qwen*`. Si un modèle le refuse, il est retiré pour ce modèle.
* Le catalogue de Groq évolue : `python -m jobbot models` signale les identifiants configurés qui n'existent plus.

## Migration depuis l'ancien dossier `job-application-agent_jordan` (PowerShell)

```powershell
# Place-toi dans le dossier qui CONTIENT l'ancien projet et ce zip (ex. $HOME)
cd $HOME

# 1. Sauvegarde complète de l'ancien dossier (fichiers cachés inclus), avant toute suppression
Copy-Item .\job-application-agent_jordan .\job-application-agent_jordan_BACKUP -Recurse -Force

# 2. Décompresse le nouveau projet
Expand-Archive .\job-application-agent.zip -DestinationPath . -Force

# 3. Récupère tes fichiers personnels
$old = ".\job-application-agent_jordan"
$new = ".\job-application-agent"
Copy-Item "$old\profile.yaml" "$new\profile.yaml"
Copy-Item "$old\resumes\resume_master_fde.md" "$new\resumes\resume_master.md"
if (Test-Path "$old\outputs\candidatures") { Copy-Item "$old\outputs\candidatures" -Destination "$new\outputs" -Recurse -Force }
if (Test-Path "$old\.playwright_session")   { Copy-Item "$old\.playwright_session" -Destination $new -Recurse -Force }

# 4. Installe (voir « Installation » plus haut), crée .env, puis vérifie
cd $new
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt; playwright install chromium
Copy-Item .env.example .env; notepad .env
python -m jobbot models

# 5. Quand tout fonctionne, supprime l'ancien dossier (puis, plus tard, la sauvegarde)
cd ..
Remove-Item .\job-application-agent_jordan -Recurse -Force
```

Pense aussi à **révoquer l'ancienne clé Groq** (elle était écrite dans l'ancien README) sur console.groq.com, et à changer le
mot de passe du compte Workday qui était écrit dans l'ancien `auto_candidatures.py`.


## À savoir

* **Les sites changent.** Les adresses de recherche WTTJ et HelloWork sont dans `config/search.yaml` (clé `sites.<site>.search_url`) :
  si une source ne renvoie rien, lance `python -m jobbot -v search --sources wttj --dry-run`, ouvre l'URL affichée dans ton
  navigateur, corrige les filtres de l'URL, et mets le modèle à jour dans le YAML. Les annonces sont repérées par le motif de
  leur URL puis lues via leur bloc JSON-LD, ce qui résiste mieux aux refontes que les sélecteurs CSS.
* **Rythme des offres 2027.** Beaucoup d'entreprises publient leurs alternances de septembre 2027 à partir de début 2027.
  Une recherche tôt dans l'année renvoie donc peu de résultats : c'est normal, relance `search` régulièrement
  (les offres déjà vues ne sont pas relues).
* **Tests** : `pip install -r requirements-dev.txt` puis `python -m pytest -q`.
