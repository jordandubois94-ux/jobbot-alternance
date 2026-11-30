"""Remplissage des formulaires de candidature (Workday, LinkedIn Easy Apply, formulaires classiques).

Deux niveaux, pour économiser les tokens du LLM et gagner en fiabilité :

1. **Règles déterministes** : prénom, nom, e-mail, téléphone, ville, code postal, LinkedIn,
   école, date de début, cases de consentement (confidentialité)… remplis directement depuis
   `profile.yaml`, sans LLM.
2. **LLM** pour les champs restants uniquement, avec l'interdiction d'inventer : « SKIP » si
   l'information n'est pas dans le profil. Les réponses libres passent par le même garde-fou
   anti-invention de technologies que le CV et la lettre.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from playwright.sync_api import Page

from ..documents import guard
from ..llm import LLMClient, LLMError
from ..profile import Profile
from ..textutils import norm, truncate

log = logging.getLogger("jobbot.forms")

# --------------------------------------------------------------------------
# Extraction des champs visibles
# --------------------------------------------------------------------------
_EXTRACT_JS = r"""
(scopeSel) => {
  const root = (scopeSel && document.querySelector(scopeSel)) || document;
  root.querySelectorAll('[data-jb-idx]').forEach(e => e.removeAttribute('data-jb-idx'));
  const shown = (el) => {
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none';
  };
  const labelOf = (el) => {
    let label = '';
    if (el.id) {
      const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (l) label = l.innerText;
    }
    if (!label) { const p = el.closest('label'); if (p) label = p.innerText; }
    if (!label) {
      const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
      label = ids.map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
    }
    if (!label) {
      const box = el.closest('fieldset, li, div[data-automation-id], div') || el.parentElement;
      if (box) label = box.innerText.slice(0, 150);
    }
    return label.replace(/\s+/g, ' ').trim();
  };
  const out = [];
  let idx = 0;
  root.querySelectorAll('input, textarea, select').forEach(el => {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'file', 'submit', 'button', 'image', 'reset', 'password', 'search'].includes(type)) return;
    const isChoice = type === 'checkbox' || type === 'radio';
    const ok = shown(el) || (isChoice && el.labels && Array.from(el.labels).some(shown));
    if (!ok) return;
    el.setAttribute('data-jb-idx', String(idx));
    out.push({
      idx, tag: el.tagName.toLowerCase(), type, name: el.name || '', ident: el.id || '',
      placeholder: el.placeholder || '', aria: el.getAttribute('aria-label') || '',
      autocomplete: el.getAttribute('autocomplete') || '', label: labelOf(el),
      required: !!el.required || el.getAttribute('aria-required') === 'true',
      value: el.value || '', checked: !!el.checked,
      selected_text: (el.tagName === 'SELECT' && el.selectedOptions[0]) ? el.selectedOptions[0].text.trim() : '',
      options: el.tagName === 'SELECT' ? Array.from(el.options).map(o => o.text.trim()).filter(Boolean) : [],
    });
    idx++;
  });
  return out;
}
"""

_MISSING_JS = r"""
(scopeSel) => {
  const root = (scopeSel && document.querySelector(scopeSel)) || document;
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const missing = [];
  const radios = new Set();
  root.querySelectorAll('input, textarea, select').forEach(el => {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) return;
    const required = el.required || el.getAttribute('aria-required') === 'true';
    if (!required || !shown(el)) return;
    let empty = false;
    if (type === 'checkbox') empty = !el.checked;
    else if (type === 'radio') {
      if (radios.has(el.name)) return;
      radios.add(el.name);
      empty = !root.querySelector('input[type=radio][name="' + CSS.escape(el.name) + '"]:checked');
    } else if (type === 'file') empty = !(el.files && el.files.length);
    else empty = !(el.value || '').trim();
    if (empty) {
      const lbl = (el.labels && el.labels[0] ? el.labels[0].innerText : (el.getAttribute('aria-label') || el.name || el.id || type));
      missing.push(lbl.replace(/\s+/g, ' ').trim().slice(0, 80));
    }
  });
  return missing;
}
"""


_PLACEHOLDER = re.compile(r"^(?:|-+.*|choisir.*|selectionn.*|select.*|veuillez.*|please.*|\.\.\.)$")


@dataclass
class FormField:
    idx: int
    tag: str
    type: str
    name: str = ""
    ident: str = ""
    placeholder: str = ""
    aria: str = ""
    autocomplete: str = ""
    label: str = ""
    required: bool = False
    value: str = ""
    checked: bool = False
    selected_text: str = ""
    options: list[str] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        """Champ vide ? Pour un menu, l'option « Choisir… » par défaut compte comme vide."""
        if self.tag == "select":
            return not self.value.strip() or bool(_PLACEHOLDER.match(norm(self.selected_text)))
        return not self.value.strip()

    @property
    def blob(self) -> str:
        return norm(" ".join([self.label, self.name, self.ident, self.placeholder, self.aria, self.autocomplete]))

    @property
    def is_choice(self) -> bool:
        return self.type in ("checkbox", "radio")


def dialog_scope(page: Page) -> str | None:
    """Les candidatures LinkedIn (Easy Apply) s'affichent dans une fenêtre modale."""
    try:
        if page.locator("[role='dialog']").first.is_visible():
            return "[role='dialog']"
    except Exception:
        pass
    return None


def extract_fields(page: Page, scope: str | None = None) -> list[FormField]:
    raw: list[dict[str, Any]] = page.evaluate(_EXTRACT_JS, scope)
    return [FormField(**{k: v for k, v in item.items() if k in FormField.__dataclass_fields__}) for item in raw]


def missing_required(page: Page, scope: str | None = None) -> list[str]:
    try:
        return list(page.evaluate(_MISSING_JS, scope))
    except Exception:
        return []


# --------------------------------------------------------------------------
# Niveau 1 : règles déterministes
# --------------------------------------------------------------------------
_NOT_PERSON = r"entreprise|societe|company|employeur|ecole|etablissement|school|poste|job|manager|referent|reference"
_CONSENT = re.compile(
    r"politique de confidentialite|rgpd|donnees personnelles|conditions generales|j'accepte|j'ai lu|"
    r"privacy|terms|consent|traitement de mes donnees|certifie|j'atteste"
)
_MARKETING = re.compile(r"newsletter|offres|alertes?|marketing|promotion|partenaires?|recevoir|actualites|communication")


def deterministic_answer(f: FormField, p: Profile) -> str | None:
    """Valeur à saisir (ou 'CHECK') quand la règle est sûre ; None sinon (-> LLM)."""
    blob = f.blob
    if f.is_choice:
        if f.type == "checkbox" and _CONSENT.search(blob) and not _MARKETING.search(blob):
            return "CHECK"
        return None
    if not f.is_empty:
        return None  # déjà rempli (par le site ou par un passage précédent)
    if f.tag == "select":
        if re.search(r"\bpays\b|country", blob):
            return next((o for o in f.options if norm(o) == "france"), None)
        return None
    kind = f.type
    if kind == "email" or re.search(r"\be-?mail\b|courriel", blob):
        return p.email
    if kind == "tel" or re.search(r"telephone|\bphone\b|mobile|portable|\btel\b", blob):
        return p.phone_local or p.phone
    if re.search(r"given-name|\bprenom\b|first.?name", blob):
        return p.first_name
    if re.search(r"family-name|nom de famille|last.?name|surname", blob) or (
            re.search(r"\bnom\b", blob) and not re.search(_NOT_PERSON, blob)):
        return p.last_name
    if re.search(r"nom complet|full.?name|\bname\b", blob) and not re.search(_NOT_PERSON, blob):
        return p.full_name
    if re.search(r"code postal|postal|zip", blob):
        return p.postal_code or None
    if re.search(r"\bville\b|\bcity\b|localite", blob) and not re.search(r"naissance|birth", blob):
        return p.city or None
    if re.search(r"linkedin", blob):
        return p.linkedin or None
    if re.search(r"\bpays\b|country", blob):
        return p.country
    if re.search(r"etablissement|universite|\becole\b|school", blob) and not re.search(r"precedent|ancien", blob):
        return p.school or None
    if re.search(r"date de debut|start date|disponib|available from|date de prise", blob):
        return _date_value(p.start_iso, kind)
    if p.end_iso and re.search(r"date de fin|end date|jusqu'au|available until|fin de (?:stage|disponibilite)", blob):
        return _date_value(p.end_iso, kind)
    return None


def _date_value(iso: str, field_type: str) -> str | None:
    """ISO pour un <input type=date>, sinon JJ/MM/AAAA."""
    if field_type == "date":
        return iso
    try:
        return date.fromisoformat(iso).strftime("%d/%m/%Y")
    except ValueError:
        return None


# --------------------------------------------------------------------------
# Niveau 2 : LLM pour les champs restants
# --------------------------------------------------------------------------
_LLM_PROMPT = """Tu remplis un formulaire de candidature ({contract}) pour l'étudiant ci-dessous, qui recherche {goal}.

PROFIL (seule source autorisée) :
{profile}

LETTRE DE MOTIVATION (à utiliser pour les champs « message », « motivation », « pourquoi nous rejoindre ») :
{letter}

OFFRE : {title} chez {company}

CHAMPS À REMPLIR (JSON) :
{fields}

Règles :
- Réponds UNIQUEMENT avec un JSON de la forme {{"0": "valeur", "3": "CHECK", "5": "SKIP"}}.
- N'invente RIEN. Si l'information n'est pas dans le profil, réponds "SKIP".
- Champ à choix (options fournies) : renvoie le texte EXACT d'une option.
- Case à cocher / bouton radio : "CHECK" seulement si l'élément doit être sélectionné (ex. autorisation de travailler en France = oui,
  type de contrat, rythme et dates du profil, niveau Bac+3). Jamais pour une newsletter, une offre commerciale ou une alerte.
- Zone de texte libre de motivation : 3 à 5 phrases simples tirées de la lettre. Aucune technologie hors profil.
- Salaire, prétentions, pièces d'identité, numéro de sécurité sociale : "SKIP"."""


def _compact(f: FormField) -> dict[str, Any]:
    item: dict[str, Any] = {"i": f.idx, "label": truncate(f.label or f.placeholder or f.name, 120), "type": f.type}
    if f.options:
        item["options"] = f.options[:30]
    if f.required:
        item["required"] = True
    return item


def llm_answers(llm: LLMClient, fields: list[FormField], profile: Profile, letter: str, title: str,
                company: str, allowed: set[str], reference: str) -> dict[int, str]:
    answers: dict[int, str] = {}
    for start in range(0, len(fields), 15):   # par lots : reste sous le budget de tokens
        chunk = fields[start:start + 15]
        prompt = _LLM_PROMPT.format(
            contract=profile.contract_label, goal=profile.search_goal, profile=profile.form_text(), letter=truncate(letter, 1400), title=title, company=company,
            fields=json.dumps([_compact(f) for f in chunk], ensure_ascii=False),
        )
        try:
            data = llm.complete_json(prompt, max_tokens=900)
        except LLMError as exc:
            log.warning("Remplissage IA indisponible : %s", exc)
            return answers
        if not isinstance(data, dict):
            continue
        valid = {f.idx: f for f in chunk}
        for key, value in data.items():
            try:
                idx = int(key)
            except (TypeError, ValueError):
                continue
            if idx not in valid or value in (None, "", "SKIP") or not isinstance(value, (str, int, float)):
                continue
            text = str(value)
            if len(text) > 30 and guard.check_text(text, allowed, reference):
                log.info("Réponse IA ignorée (contenu non conforme) pour %r", valid[idx].label)
                continue
            answers[idx] = text
    return answers


# --------------------------------------------------------------------------
# Saisie dans la page
# --------------------------------------------------------------------------
def _pick_option(options: list[str], wanted: str) -> str | None:
    wanted_n = norm(wanted)
    for option in options:
        if norm(option) == wanted_n:
            return option
    for option in options:
        if wanted_n and (wanted_n in norm(option) or norm(option) in wanted_n) and norm(option):
            return option
    return None


def apply_answers(page: Page, fields: list[FormField], answers: dict[int, str]) -> int:
    by_idx = {f.idx: f for f in fields}
    filled = 0
    for idx, value in answers.items():
        f = by_idx.get(idx)
        if not f:
            continue
        locator = page.locator(f'[data-jb-idx="{idx}"]').first
        try:
            if f.tag == "select":
                option = _pick_option(f.options, value)
                if not option:
                    continue
                locator.select_option(label=option)
            elif f.is_choice:
                if value.upper() in ("CHECK", "OUI", "YES", "TRUE", "1"):
                    locator.check(force=True)
                else:
                    continue
            else:
                locator.fill(value)
                locator.dispatch_event("change")
                locator.dispatch_event("blur")
            filled += 1
        except Exception as exc:
            log.debug("Champ %r non rempli (%s)", f.label, exc)
    return filled


def fill_form_step(page: Page, llm: LLMClient | None, profile: Profile, *, letter: str, title: str,
                   company: str, master_md: str) -> int:
    """Remplit les champs visibles de l'étape courante. Retourne le nombre de champs remplis."""
    scope = dialog_scope(page)
    fields = extract_fields(page, scope)
    if not fields:
        return 0

    answers: dict[int, str] = {}
    for f in fields:
        value = deterministic_answer(f, profile)
        if value:
            answers[f.idx] = value

    remaining = [f for f in fields if f.idx not in answers and f.is_empty and not f.checked
                 and (not f.is_choice or f.required)]
    if llm and remaining:
        allowed = guard.allowed_tech(master_md, profile.facts_text())
        answers.update(llm_answers(llm, remaining, profile, letter, title, company, allowed,
                                   master_md + "\n" + profile.facts_text()))
    return apply_answers(page, fields, answers)


def fill_listboxes(page: Page, llm: LLMClient | None, profile: Profile) -> int:
    """Menus déroulants personnalisés (Workday) : ouvre chaque menu vide et choisit une option."""
    if llm is None:
        return 0
    buttons = page.locator("button[aria-haspopup='listbox']")
    filled = 0
    for index in range(buttons.count()):
        button = buttons.nth(index)
        try:
            if not button.is_visible():
                continue
            current = norm(button.inner_text())
            if current and current not in ("select one", "selectionner", "choisir", "select"):
                continue
            label = button.evaluate(
                "el => ((el.closest('[data-automation-id], fieldset, div') || el.parentElement).innerText || '')"
                ".replace(/\\s+/g, ' ').trim().slice(0, 140)"
            )
            button.click()
            page.wait_for_timeout(600)
            option_loc = page.locator("[role='option']")
            options = [option_loc.nth(i).inner_text().strip() for i in range(min(option_loc.count(), 35))]
            options = [o for o in options if o]
            if not options:
                page.keyboard.press("Escape")
                continue
            prompt = (f"Choisis l'option exacte pour {profile.full_name} (étudiant {profile.school}, vit à {profile.city}, "
                      f"niveau {profile.level}, recherche {profile.search_goal}, "
                      f"autorisation de travail : {profile.work_authorization or 'France'}).\n"
                      f"Champ : {label!r}\nOptions : {options}\n"
                      "Réponds UNIQUEMENT avec le texte exact d'une option, ou SKIP si tu ne sais pas.")
            choice = llm.complete(prompt, max_tokens=120, temperature=0.0).strip().strip('"')
            target = _pick_option(options, choice) if choice and choice.upper() != "SKIP" else None
            if target:
                page.locator("[role='option']", has_text=target).first.click()
                filled += 1
                page.wait_for_timeout(400)
            else:
                page.keyboard.press("Escape")
        except Exception:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
    return filled


# --------------------------------------------------------------------------
# Téléversement du CV et de la lettre
# --------------------------------------------------------------------------
def upload_documents(page: Page, cv_pdf: Path, letter_pdf: Path | None) -> list[str]:
    uploaded: list[str] = []
    inputs = page.locator('input[type="file"]')
    for index in range(inputs.count()):
        field_input = inputs.nth(index)
        try:
            context_text = norm(field_input.evaluate(
                """el => {
                    const own = Array.from(el.labels || []).map(l => l.innerText).join(' ') + ' ' +
                                (el.getAttribute('aria-label') || '') + ' ' + (el.name || '') + ' ' + (el.id || '');
                    if (own.trim().length > 3) return own;
                    const box = el.closest('div, section, fieldset, label') || el.parentElement;
                    return ((box && box.innerText) || '').slice(0, 200);
                }"""))
            wants_letter = any(k in context_text for k in ("lettre", "cover", "motivation", "supplementaire", "additional"))
            if wants_letter and letter_pdf:
                field_input.set_input_files(str(letter_pdf))
                uploaded.append(letter_pdf.name)
            elif not wants_letter and cv_pdf.name not in uploaded:
                field_input.set_input_files(str(cv_pdf))
                uploaded.append(cv_pdf.name)
            elif letter_pdf and letter_pdf.name not in uploaded:
                field_input.set_input_files(str(letter_pdf))
                uploaded.append(letter_pdf.name)
            page.wait_for_timeout(1200)
        except Exception as exc:
            log.debug("Téléversement impossible sur le champ %d (%s)", index, exc)
    return uploaded
