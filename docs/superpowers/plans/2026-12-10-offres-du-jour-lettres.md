# jobbot simplifié — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transformer jobbot en outil quotidien : nouvelles offres -> lettre de motivation (PDF + txt) -> page récap HTML ; plus de CV ni de dépôt.

**Architecture:** On allège le projet existant. Scraping, filtres, pistes, mémoire SQLite, lettre + garde-fou + rendu PDF sont conservés. `submission/`, `resume.py`, `ai_review.py` sont supprimés. Nouveau module `documents/recap.py`, `bundle.py` réduit à la lettre, nouvelles commandes CLI.

**Tech Stack:** Python 3.10+, Playwright (scraping + PDF), pypdf, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-12-10-offres-du-jour-lettres-design.md`

## Global Constraints
- Textes visibles en français.
- Statuts : `rejected`, `kept`, `ready`, `sent`, `failed` ; migration `generated->ready`, `applied->sent`, `skipped->ready`.
- Dossiers : `outputs/AAAA-MM-JJ/NN_entreprise_poste/` avec `Lettre_Motivation_<suffixe>.pdf`, `Lettre_Motivation_<suffixe>.txt`, `infos_offre.txt`, `offre.json` ; récap : `outputs/AAAA-MM-JJ/recap.html`.
- `.env` : uniquement `LLM_*` et `SCRAPE_HEADLESS`.
- Pas de commit Git sans demande explicite de l'utilisateur (les étapes « Commit » sont remplacées par « lancer toute la suite »).

## Review Focus
- Lettre en échec (PDF impossible) : l'offre passe `failed`, les autres continuent ; jamais d'arrêt global.
- Deux lancements le même jour : numéros `NN` qui continuent (pas d'écrasement) et récap qui contient les offres des deux lancements.
- Caractères spéciaux (`<`, `&`, guillemets) dans titre/entreprise/lettre : échappés dans `recap.html`.
- Base existante (statuts `generated`/`applied`) : migrée sans perte au premier lancement.
- `envoyee 99` inexistant : message clair, code retour non nul, rien modifié.

---

### Task 1: Retirer le code devenu inutile

**Files:**
- Delete: `jobbot/submission/` (tout), `jobbot/documents/resume.py`, `jobbot/filtering/ai_review.py`, `tests/test_applier.py`, `tests/test_forms.py`
- Modify: `jobbot/pipeline.py` (`decide` sans LLM, suppression de `run_apply`/`resolve_folder`), `jobbot/cli.py` (retirer `apply`, `login`, `--no-ai` de search/add), `jobbot/settings.py` (retirer `browser_profile_dir`, `linkedin_*`, `ats_*`), `jobbot/profile.py` (retirer `form_text` si inutilisé), `.env.example`, `tests/test_documents.py`, `tests/test_stage_track.py`, `tests/test_cv_source.py`, `tests/test_pipeline.py` (retirer les tests de CV/accroche/formulaires/apply)

**Interfaces:**
- Produces: `decide(offer: JobOffer, cfg: FilterConfig, store: OfferStore) -> tuple[str, str]` ; `run_search(settings, store, *, sources=None, max_per_source=None, dry_run=False, recheck=False, tracks=None, say=print) -> SearchReport`

- [ ] Step 1: Supprimer les fichiers listés ; `grep -rn "submission\|resume\b\|ai_review\|linkedin_email\|ats_" jobbot tests` ne doit plus rien trouver (hors `resume_master`).
- [ ] Step 2: Adapter `decide`, `run_search`, `add_offer_from_url` (plus de paramètre `use_ai`/`llm`).
- [ ] Step 3: `python -m pytest -q` -> tout passe.

### Task 2: Statuts et migration de la base

**Files:** Modify `jobbot/storage.py` ; Test `tests/test_storage_scraping.py`

**Interfaces:**
- Produces: `STATUSES = ("rejected", "kept", "ready", "sent", "failed")` ; `OfferStore.find_by_folder_prefix(...)` n'est PAS ajouté (résolution faite en CLI).

- [ ] Step 1: Tests :
```python
def test_migration_des_anciens_statuts(tmp_path):
    db = tmp_path / "j.db"
    store = OfferStore(db); offer = JobOffer(url="https://x.com/1", title="Dev", company="A")
    store._db.execute("PRAGMA ignore_check_constraints=1")
    store.save(offer, "kept"); store._db.execute("UPDATE offers SET status='applied'"); store._db.commit(); store.close()
    assert OfferStore(db).get(offer.key).status == "sent"
# idem generated -> ready, skipped -> ready
def test_statuts_valides():
    assert STATUSES == ("rejected", "kept", "ready", "sent", "failed")
```
- [ ] Step 2: Échec attendu, puis migration via `UPDATE offers SET status=... WHERE status=...` dans `__init__`.
- [ ] Step 3: `python -m pytest -q` -> tout passe.

### Task 3: Dossier lettre du jour

**Files:** Modify `jobbot/documents/bundle.py`, `jobbot/settings.py` (`outputs_dir = root/"outputs"`), `jobbot/pipeline.py` ; Test `tests/test_documents.py`, `tests/test_pipeline.py`

**Interfaces:**
- Produces:
  - `day_dir(outputs_dir: Path, today: date) -> Path` -> `outputs_dir / today.isoformat()`
  - `Bundle(folder: Path, letter_pdf: Path, letter_txt: Path, offer: JobOffer)` ; `load_bundle(folder: Path) -> Bundle`
  - `generate_bundle(offer, *, llm, settings, profile, master_md, renderer, today: date | None = None) -> Bundle` (écrit dans `day_dir(...)`, numérotation `next_folder` sur ce dossier)
  - `run_letters(settings, store, profile, *, limit=None, use_ai=True, today=None, say=print) -> list[Bundle]` : traite les `kept`, passe chaque offre à `ready` (folder renseigné) ou `failed`.

- [ ] Step 1: Tests :
  - `test_dossier_du_jour_contient_lettre_pdf_et_txt` : après `run_letters(..., use_ai=False, today=date(2026,12,10))`, dossier `out/2026-12-10/01_globex_...` contient `Lettre_Motivation_Doe_Jane.pdf`, `.txt`, `infos_offre.txt`, `offre.json` et **aucun** `CV_*` ; statut `ready`.
  - `test_deuxieme_lancement_du_jour_continue_la_numerotation` : 2e offre ajoutée puis `run_letters` -> dossier `02_...`.
  - `test_echec_pdf_passe_en_failed_et_continue` : `monkeypatch` de `generate_bundle` qui lève `DocumentError` pour la 1re offre -> 1re `failed`, 2e `ready`.
- [ ] Step 2: Implémenter (le `.txt` = paragraphes complets avec « Madame, Monsieur, » et formule finale, prêt à coller).
- [ ] Step 3: `python -m pytest -q` -> tout passe.

### Task 4: Page récap HTML

**Files:** Create `jobbot/documents/recap.py` ; Test `tests/test_recap.py`

**Interfaces:**
- Consumes: `Bundle`, `load_bundle`, `day_dir` (Task 3) ; `StoredOffer` (storage)
- Produces: `write_recap(day: Path, items: list[tuple[Bundle, str]]) -> Path` (`str` = statut), écrit `day/"recap.html"` ; `recap_for_day(settings, store, today) -> Path | None` (toutes les offres `ready`/`sent` dont `folder` est dans le dossier du jour, triées par nom de dossier ; None si aucune).

- [ ] Step 1: Tests :
  - `test_recap_contient_une_carte_par_offre` : 2 bundles -> 2 `class="card"`, URL de candidature (`apply_url` sinon `url`) en `href`, lien relatif vers le PDF.
  - `test_recap_echappe_le_html` : entreprise `A<b>&Co` -> `A&lt;b&gt;&amp;Co` présent, `<b>&Co` absent.
  - `test_recap_marque_les_offres_envoyees` : statut `sent` -> texte « Envoyée ».
- [ ] Step 2: HTML autonome (CSS inline, bouton « Copier la lettre » via `navigator.clipboard.writeText` sur un `<textarea>` caché), en-tête avec date et nombre d'offres, points d'attention en liste.
- [ ] Step 3: `python -m pytest -q` -> tout passe.

### Task 5: Commandes, README, configuration

**Files:** Modify `jobbot/cli.py`, `README.md`, `.env.example`, `requirements.txt` (inchangé sauf commentaires) ; Test `tests/test_cli.py`

**Interfaces:**
- Consumes: `run_search`, `run_letters`, `recap_for_day`, `load_bundle`
- Produces: commandes `run` (défaut sans argument : search -> letters -> recap -> `webbrowser.open`, option `--no-open`), `search`, `letters [--limit] [--no-ai]`, `add <url> [--kind] [--force]`, `envoyee <NN|chemin> [--jour AAAA-MM-JJ]`, `status [--status]`, `models` ; `resolve_folder(settings, arg, today) -> Path` : chemin direct, sinon préfixe dans le dossier du jour, sinon dans les dossiers de jours du plus récent au plus ancien.

- [ ] Step 1: Tests :
  - `test_envoyee_marque_sent_et_regenere_le_recap` -> statut `sent`, recap contient « Envoyée ».
  - `test_envoyee_inconnu_retourne_2` -> `main(["envoyee","99"]) == 2`, rien modifié.
  - `test_sans_argument_lance_run` : `_parser().parse_args([])` donne `command == "run"`.
- [ ] Step 2: Implémenter ; README réécrit (installation, commande du jour, `envoyee`, filtres, arborescence).
- [ ] Step 3: `python -m pytest -q` -> tout passe ; `python -m jobbot --help` s'affiche.
- [ ] Step 4: Essai réel : `python -m jobbot search --dry-run --sources wttj` puis `python -m jobbot run --no-open --max 3` et ouverture du `recap.html` produit.
