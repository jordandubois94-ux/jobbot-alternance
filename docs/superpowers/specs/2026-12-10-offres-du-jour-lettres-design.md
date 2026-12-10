# jobbot simplifié : offres du jour + lettres de motivation

## Intention
Chaque jour, trouver les nouvelles offres (alternance + stage, développeur web, Île-de-France) et préparer pour chacune
une lettre de motivation adaptée. Jordan envoie lui-même ses candidatures avec son CV habituel : le bot ne touche plus
au CV et ne dépose plus rien.

## Objectifs
- Une commande quotidienne : `python -m jobbot` = recherche + lettres + ouverture de la page récap du jour.
- « Offres du jour » = toutes les offres **jamais vues** depuis le dernier lancement (mémoire SQLite conservée).
- Lettre en PDF 1 page + texte `.txt` à copier.
- Page `recap.html` du jour : une carte par offre (lien pour postuler, entreprise, poste, piste, points à vérifier,
  lettre avec bouton « copier », lien vers le PDF).
- Suivi : `python -m jobbot envoyee <NN|dossier>` marque une offre comme envoyée ; `status` liste les offres.

## Non-objectifs
- Pas de CV adapté, pas de dépôt automatique, pas de validation o/n, pas de connexion LinkedIn/Workday.
- Pas de contre-vérification IA des offres (le LLM ne sert qu'aux lettres).

## Anti-objectifs
- Une lettre qui invente une compétence/techno : le garde-fou anti-invention reste obligatoire.
- Perdre des offres : une offre dont la lettre a échoué passe « failed » et est retraitée au prochain lancement.

## Approches
1. **Alléger le projet existant (retenue)** : on garde scraping, filtres, pistes, mémoire, lettre + garde-fou + PDF,
   déjà réglés et testés ; on supprime `submission/`, `resume.py`, `ai_review.py`.
2. Réécrire de zéro un petit script : plus court, mais perd les scrapers/filtres réglés et 185 tests.

## Conception
- Commandes : `run` (défaut, sans argument), `search`, `letters`, `add <url>`, `envoyee <NN>`, `status`, `models`.
- Statuts : `rejected`, `kept` (retenue, lettre à faire), `ready` (lettre prête), `sent` (envoyée par Jordan),
  `failed`. Les anciennes lignes `generated`/`applied`/`skipped` de la base sont converties (`ready`/`sent`/`ready`).
- Dossiers : `outputs/AAAA-MM-JJ/NN_entreprise_poste/` contenant `Lettre_Motivation_<Nom>_<Prénom>.pdf`,
  `Lettre_Motivation_<Nom>_<Prénom>.txt`, `infos_offre.txt`, `offre.json`. `outputs/AAAA-MM-JJ/recap.html`.
- La page récap est générée à partir de toutes les offres `ready`/`sent` dont le dossier est dans le jour ; elle est
  régénérée à chaque lancement du jour (les offres d'un 2e lancement s'ajoutent).
- Source de faits de la lettre : `profile.yaml` via `cv_source.load_cv_master` (inchangé).
- `.env` : seules les variables LLM et `SCRAPE_HEADLESS` restent.
- README réécrit, tests du code supprimé retirés, tests ajoutés pour lettres, récap et `envoyee`.

## Choix laissés au développeur (marqués comme tels)
- Mise en forme de la page récap (HTML autonome, sans dépendance externe).
- `envoyee` accepte un préfixe `NN` cherché d'abord dans le dossier du jour, puis dans les plus récents.
