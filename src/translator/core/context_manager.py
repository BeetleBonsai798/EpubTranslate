"""Context management for characters, places, terms, and translation notes.

Schema (concept-oriented; each entry holds all forms of one concept):
- characters: {primary_original: {translated, gender, aliases: [{original, translated}], speech_style}}
- places:     {primary_original: {translated, aliases: [{original, translated}]}}
- terms:      {primary_original: {translated, category, aliases: [{original, translated}]}}
- notes:      {key: {category, rule}}

Update flow merges incoming entries by primary OR any alias overlap, supports renames
(the primary key changes; old primary becomes an alias), and runs a dedupe pass after
each batch to merge entries that share any name.
"""

import json
import logging
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Callable, Tuple, TYPE_CHECKING
from xml.sax.saxutils import escape, quoteattr

if TYPE_CHECKING:
    from .context_embedding_manager import ContextEmbeddingManager
    from .context_filter import ContextFilter

logger = logging.getLogger(__name__)


def _norm_alias(value) -> Optional[Dict[str, str]]:
    """Normalise an incoming alias dict; returns None if invalid."""
    if not isinstance(value, dict):
        return None
    orig = (value.get('original') or '').strip()
    trans = (value.get('translated') or '').strip()
    if not orig or not trans:
        return None
    return {'original': orig, 'translated': trans}


def _alias_originals(entry: Dict) -> List[str]:
    return [a['original'] for a in entry.get('aliases', []) if a.get('original')]


def _entry_names(primary: str, entry: Dict) -> set:
    """All source-language names for an entry: primary + every alias original."""
    names = {primary} if primary else set()
    names.update(_alias_originals(entry))
    return {n for n in names if n}


def _entry_translateds(entry: Dict) -> set:
    """All English forms for an entry: primary `translated` + every alias `translated`."""
    out = set()
    primary_t = (entry.get('translated') or '').strip()
    if primary_t:
        out.add(primary_t)
    for a in entry.get('aliases', []):
        t = (a.get('translated') or '').strip()
        if t:
            out.add(t)
    return out


class ContextManager:
    """Manages translation context for an EPUB project.

    Holds in-memory stores of characters/places/terms/notes and persists each to its own
    JSON file inside ``{output_folder}/context/``. Filenames are NOT prefixed with the
    EPUB name — the per-EPUB output folder already disambiguates them.
    """

    VALID_GENDERS = {'male', 'female', 'not_clear'}
    VALID_TERM_CATEGORIES = {
        'spell', 'weapon', 'skill', 'technique', 'ability',
        'item', 'artifact', 'race', 'other'
    }
    VALID_NOTE_CATEGORIES = {'style', 'convention', 'narrative'}

    def __init__(
        self,
        output_folder: str,
        epub_name: str,
        context_mode: bool = False,
        notes_mode: bool = False
    ):
        self.output_folder = Path(output_folder)
        self.epub_name = epub_name
        self.context_mode = context_mode
        self.notes_mode = notes_mode

        self.context_folder = self.output_folder / "context"
        self.context_folder.mkdir(parents=True, exist_ok=True)

        self.character_file = self.context_folder / "characters.json"
        self.place_file = self.context_folder / "places.json"
        self.terms_file = self.context_folder / "terms.json"
        self.notes_file = self.context_folder / "notes.json"

        self.characters: "OrderedDict[str, Dict]" = self.load_characters()
        self.places: "OrderedDict[str, Dict]" = self.load_places()
        self.terms: "OrderedDict[str, Dict]" = self.load_terms()
        self.notes: "OrderedDict[str, Dict]" = self.load_notes()

        self._embedding_manager: Optional['ContextEmbeddingManager'] = None
        self._use_rag: bool = False

        self._context_filter: Optional['ContextFilter'] = None
        self._use_context_filter: bool = False
        self._filter_characters: bool = False
        self._filter_places: bool = True
        self._filter_terms: bool = True

    # ------------------------------------------------------------------ load

    def load_characters(self) -> "OrderedDict[str, Dict]":
        if not self.context_mode or not self.character_file.exists():
            return OrderedDict()
        try:
            with open(self.character_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            result = OrderedDict()
            for orig, value in data.items():
                if not isinstance(value, dict):
                    continue
                aliases: List[Dict[str, str]] = []
                for a in value.get('aliases', []) or []:
                    norm = _norm_alias(a)
                    if norm:
                        aliases.append(norm)
                result[orig] = {
                    'translated': value.get('translated', ''),
                    'gender': value.get('gender', 'not_clear') if value.get('gender') in self.VALID_GENDERS else 'not_clear',
                    'aliases': aliases,
                    'speech_style': value.get('speech_style', '') or '',
                }
            logger.info(f"Loaded {len(result)} characters from {self.character_file}")
            return result
        except Exception as e:
            logger.error(f"Error loading characters: {e}", exc_info=True)
            return OrderedDict()

    def load_places(self) -> "OrderedDict[str, Dict]":
        if not self.context_mode or not self.place_file.exists():
            return OrderedDict()
        try:
            with open(self.place_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            result = OrderedDict()
            for orig, value in data.items():
                if not isinstance(value, dict):
                    continue
                aliases: List[Dict[str, str]] = []
                for a in value.get('aliases', []) or []:
                    norm = _norm_alias(a)
                    if norm:
                        aliases.append(norm)
                result[orig] = {
                    'translated': value.get('translated', ''),
                    'aliases': aliases,
                }
            logger.info(f"Loaded {len(result)} places from {self.place_file}")
            return result
        except Exception as e:
            logger.error(f"Error loading places: {e}", exc_info=True)
            return OrderedDict()

    def load_terms(self) -> "OrderedDict[str, Dict]":
        if not self.context_mode or not self.terms_file.exists():
            return OrderedDict()
        try:
            with open(self.terms_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            result = OrderedDict()
            for orig, value in data.items():
                if not isinstance(value, dict):
                    continue
                aliases: List[Dict[str, str]] = []
                for a in value.get('aliases', []) or []:
                    norm = _norm_alias(a)
                    if norm:
                        aliases.append(norm)
                category = value.get('category', 'other') or 'other'
                if category not in self.VALID_TERM_CATEGORIES:
                    category = 'other'
                result[orig] = {
                    'translated': value.get('translated', ''),
                    'category': category,
                    'aliases': aliases,
                }
            logger.info(f"Loaded {len(result)} terms from {self.terms_file}")
            return result
        except Exception as e:
            logger.error(f"Error loading terms: {e}", exc_info=True)
            return OrderedDict()

    def load_notes(self) -> "OrderedDict[str, Dict]":
        if not self.notes_mode or not self.notes_file.exists():
            return OrderedDict()
        try:
            with open(self.notes_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            result = OrderedDict()
            for key, value in data.items():
                if not isinstance(value, dict):
                    continue
                category = (value.get('category') or '').strip().lower()
                rule = (value.get('rule') or '').strip()
                if category not in self.VALID_NOTE_CATEGORIES or not rule:
                    continue
                result[key] = {'category': category, 'rule': rule}
            logger.info(f"Loaded {len(result)} notes from {self.notes_file}")
            return result
        except Exception as e:
            logger.error(f"Error loading notes: {e}", exc_info=True)
            return OrderedDict()

    # ------------------------------------------------------------------ save

    def save_characters(self) -> bool:
        if not self.context_mode:
            return True
        try:
            with open(self.character_file, 'w', encoding='utf-8') as f:
                json.dump(dict(self.characters), f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"Error saving character file: {e}", exc_info=True)
            return False

    def save_places(self) -> bool:
        if not self.context_mode:
            return True
        try:
            with open(self.place_file, 'w', encoding='utf-8') as f:
                json.dump(dict(self.places), f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"Error saving place file: {e}", exc_info=True)
            return False

    def save_terms(self) -> bool:
        if not self.context_mode:
            return True
        try:
            with open(self.terms_file, 'w', encoding='utf-8') as f:
                json.dump(dict(self.terms), f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"Error saving terms file: {e}", exc_info=True)
            return False

    def save_notes(self) -> bool:
        if not self.notes_mode:
            return True
        try:
            with open(self.notes_file, 'w', encoding='utf-8') as f:
                json.dump(dict(self.notes), f, ensure_ascii=False, indent=2)
            return True
        except Exception as e:
            logger.error(f"Error saving notes file: {e}", exc_info=True)
            return False

    # ------------------------------------------------------------------ helpers

    def _find_entry_by_any_name(self, store: "OrderedDict[str, Dict]", names: List[str]) -> Tuple[Optional[str], Optional[Dict]]:
        """Locate an entry whose primary or any alias matches any name in ``names``."""
        wanted = {n for n in names if n}
        if not wanted:
            return None, None
        for primary, entry in store.items():
            if primary in wanted:
                return primary, entry
            for ao in _alias_originals(entry):
                if ao in wanted:
                    return primary, entry
        return None, None

    def _find_entry_by_translated(
        self, store: "OrderedDict[str, Dict]", translated: str,
    ) -> Tuple[Optional[str], Optional[Dict]]:
        """Locate an entry whose primary `translated` OR any alias `translated` matches.

        Used as a fallback when an 'exists' entry's `original` is not in the glossary —
        a matching English form is a strong signal the model is referring to a known
        entity by a new alias form.
        """
        if not translated:
            return None, None
        for primary, entry in store.items():
            if entry.get('translated') == translated:
                return primary, entry
            for a in entry.get('aliases', []):
                if a.get('translated') == translated:
                    return primary, entry
        return None, None

    def _merge_aliases(
        self,
        existing: List[Dict[str, str]],
        new_aliases: List[Dict[str, str]],
        skip_originals: set,
    ) -> List[Dict[str, str]]:
        merged: "OrderedDict[str, str]" = OrderedDict()
        for a in existing:
            if a['original'] not in skip_originals:
                merged[a['original']] = a['translated']
        for a in new_aliases:
            if a['original'] in skip_originals:
                continue
            merged[a['original']] = a['translated']
        return [{'original': k, 'translated': v} for k, v in merged.items()]

    def _swap_primary(
        self,
        store: "OrderedDict[str, Dict]",
        old_primary: str,
        new_primary: str,
        entry: Dict,
    ) -> None:
        """Make ``new_primary`` the primary key for ``entry``; old_primary moves to aliases.

        Preserves insertion order. Removes ``new_primary`` from aliases if present.
        """
        if old_primary == new_primary:
            return

        old_translated = entry.get('translated', '')

        # Strip new_primary from aliases (it's about to be the primary)
        entry['aliases'] = [
            a for a in entry.get('aliases', [])
            if a.get('original') != new_primary
        ]
        # Add old_primary as an alias (preserving its translation) if not already there
        existing_alias_originals = {a['original'] for a in entry['aliases']}
        if old_primary and old_primary not in existing_alias_originals:
            entry['aliases'].append({'original': old_primary, 'translated': old_translated})

        # Re-key: rebuild the OrderedDict preserving order, swapping the key
        rebuilt = OrderedDict()
        for k, v in store.items():
            if k == old_primary:
                rebuilt[new_primary] = v
            else:
                rebuilt[k] = v
        store.clear()
        store.update(rebuilt)

    # ------------------------------------------------------------------ update: characters

    def update_characters(self, characters_data: List[Dict]) -> Tuple[set, set]:
        """Process characters from a chunk response.

        Returns ``(added_primaries, updated_primaries)`` — the primary keys whose
        action finalized as 'add' or 'update' in this batch. 'exists' acknowledgements
        are not tracked. The caller uses these sets to gate ``revise_characters``.
        """
        added_primaries: set = set()
        updated_primaries: set = set()
        if not self.context_mode or not characters_data:
            return added_primaries, updated_primaries

        added = 0
        updated = 0
        unchanged = 0

        for char_info in characters_data:
            if not isinstance(char_info, dict):
                continue

            raw_action = char_info.get('action')
            action = (raw_action or '').strip().lower()
            if action not in ('add', 'update', 'exists'):
                logger.warning(
                    f"Character entry missing/invalid action ({raw_action!r}); defaulting to 'add'. "
                    f"Original: {char_info.get('original')!r}. Updates may be lost — model should emit action."
                )
                action = 'add'

            new_primary = (char_info.get('original') or '').strip()
            if not new_primary:
                continue

            new_translated = (char_info.get('translated') or '').strip()

            new_gender = (char_info.get('gender') or 'not_clear').strip().lower()
            if new_gender not in self.VALID_GENDERS:
                new_gender = 'not_clear'

            new_aliases: List[Dict[str, str]] = []
            seen_alias_orig = set()
            for a in (char_info.get('aliases') or []):
                norm = _norm_alias(a)
                if not norm or norm['original'] == new_primary:
                    continue
                if norm['original'] in seen_alias_orig:
                    continue
                seen_alias_orig.add(norm['original'])
                new_aliases.append(norm)

            new_speech = (char_info.get('speech_style') or '').strip()

            search_names = [new_primary] + [a['original'] for a in new_aliases]
            existing_primary, existing_entry = self._find_entry_by_any_name(self.characters, search_names)

            # Forgiving action correction:
            #   - 'add' but match exists:
            #       - rename pattern → 'update' so the primary swap fires
            #       - same primary + model brought new alias forms not yet in entry
            #         → 'update' so those aliases get merged in (model commonly uses
            #         'add' when really meaning 'add this new alias form')
            #       - otherwise (model used an alias as `original`, or no new info)
            #         → 'exists' (preserve fields, drop any new aliases for safety)
            #   - 'exists' but no match by `original`: try matching by `translated`. If found,
            #     the model is using a new alias form for an existing entry — auto-add as
            #     alias and skip. Else fall back to 'add' if we have a translation.
            #   - 'update' but no match → fall back to 'add' if we have a translation.
            if action == 'add' and existing_entry is not None:
                existing_alias_originals = {a['original'] for a in existing_entry.get('aliases', [])}
                new_alias_originals = {a['original'] for a in new_aliases}
                rename_intent = (
                    existing_primary != new_primary
                    and (existing_primary in new_alias_originals
                         or new_primary not in existing_alias_originals)
                )
                if rename_intent:
                    action = 'update'
                elif existing_primary == new_primary and (new_alias_originals - existing_alias_originals):
                    action = 'update'
                else:
                    action = 'exists'
            elif action == 'exists' and existing_entry is None:
                matched_primary, matched_entry = self._find_entry_by_translated(
                    self.characters, new_translated
                )
                if matched_entry is not None and new_primary != matched_primary:
                    matched_alias_originals = {a['original'] for a in matched_entry.get('aliases', [])}
                    if new_primary not in matched_alias_originals:
                        matched_entry['aliases'].append(
                            {'original': new_primary, 'translated': new_translated}
                        )
                        updated += 1
                    else:
                        unchanged += 1
                    continue
                elif new_translated:
                    action = 'add'
                else:
                    logger.warning(
                        f"Character '{new_primary}' marked 'exists' but no match in glossary "
                        "and no translation provided; skipping"
                    )
                    continue
            elif action == 'update' and existing_entry is None:
                if new_translated:
                    action = 'add'
                else:
                    logger.warning(
                        f"Character '{new_primary}' marked 'update' but no match in glossary "
                        "and no translation provided; skipping"
                    )
                    continue

            if action == 'exists':
                # New schema: 'exists' carries `translated` but no aliases — just confirm presence.
                unchanged += 1
            elif action == 'update':
                # Decide if the primary is changing legitimately (rename) vs the model
                # just using an alias form as `original`. If new_primary is already an
                # alias of this entry AND the model didn't list existing_primary in its
                # own aliases, treat it as in-place update (no key swap).
                if existing_primary != new_primary:
                    existing_alias_originals = {a['original'] for a in existing_entry.get('aliases', [])}
                    new_alias_originals = {a['original'] for a in new_aliases}
                    is_rename = (
                        new_primary not in existing_alias_originals
                        or existing_primary in new_alias_originals
                    )
                    if is_rename:
                        self._swap_primary(self.characters, existing_primary, new_primary, existing_entry)
                        skip_originals = {new_primary}
                        tracking_key = new_primary
                    else:
                        skip_originals = {existing_primary}
                        tracking_key = existing_primary
                else:
                    skip_originals = {new_primary}
                    tracking_key = new_primary

                if new_translated:
                    existing_entry['translated'] = new_translated
                if new_gender != 'not_clear':
                    existing_entry['gender'] = new_gender
                if new_speech:
                    existing_entry['speech_style'] = new_speech
                existing_entry['aliases'] = self._merge_aliases(
                    existing_entry.get('aliases', []),
                    new_aliases,
                    skip_originals=skip_originals,
                )
                updated += 1
                updated_primaries.add(tracking_key)
            else:  # add
                if not new_translated:
                    continue
                self.characters[new_primary] = {
                    'translated': new_translated,
                    'gender': new_gender,
                    'aliases': new_aliases,
                    'speech_style': new_speech,
                }
                added += 1
                added_primaries.add(new_primary)

        merged_pairs = self._dedupe_store(self.characters, kind='character')

        if added or updated or merged_pairs:
            logger.info(
                f"Updated characters: {added} added, {updated} modified, "
                f"{unchanged} acknowledged, {merged_pairs} dedupe-merges"
            )
            self.save_characters()

        return added_primaries, updated_primaries

    # ------------------------------------------------------------------ update: places

    def update_places(self, places_data: List[Dict]) -> Tuple[set, set]:
        """Returns ``(added_primaries, updated_primaries)`` for revision gating."""
        added_primaries: set = set()
        updated_primaries: set = set()
        if not self.context_mode or not places_data:
            return added_primaries, updated_primaries

        added = 0
        updated = 0
        unchanged = 0

        for place_info in places_data:
            if not isinstance(place_info, dict):
                continue

            raw_action = place_info.get('action')
            action = (raw_action or '').strip().lower()
            if action not in ('add', 'update', 'exists'):
                logger.warning(
                    f"Place entry missing/invalid action ({raw_action!r}); defaulting to 'add'. "
                    f"Original: {place_info.get('original')!r}. Updates may be lost — model should emit action."
                )
                action = 'add'

            new_primary = (place_info.get('original') or '').strip()
            if not new_primary:
                continue

            new_translated = (place_info.get('translated') or '').strip()

            new_aliases: List[Dict[str, str]] = []
            seen = set()
            for a in (place_info.get('aliases') or []):
                norm = _norm_alias(a)
                if not norm or norm['original'] == new_primary:
                    continue
                if norm['original'] in seen:
                    continue
                seen.add(norm['original'])
                new_aliases.append(norm)

            search_names = [new_primary] + [a['original'] for a in new_aliases]
            existing_primary, existing_entry = self._find_entry_by_any_name(self.places, search_names)

            if action == 'add' and existing_entry is not None:
                existing_alias_originals = {a['original'] for a in existing_entry.get('aliases', [])}
                new_alias_originals = {a['original'] for a in new_aliases}
                rename_intent = (
                    existing_primary != new_primary
                    and (existing_primary in new_alias_originals
                         or new_primary not in existing_alias_originals)
                )
                if rename_intent:
                    action = 'update'
                elif existing_primary == new_primary and (new_alias_originals - existing_alias_originals):
                    action = 'update'
                else:
                    action = 'exists'
            elif action == 'exists' and existing_entry is None:
                matched_primary, matched_entry = self._find_entry_by_translated(
                    self.places, new_translated
                )
                if matched_entry is not None and new_primary != matched_primary:
                    matched_alias_originals = {a['original'] for a in matched_entry.get('aliases', [])}
                    if new_primary not in matched_alias_originals:
                        matched_entry['aliases'].append(
                            {'original': new_primary, 'translated': new_translated}
                        )
                        updated += 1
                    else:
                        unchanged += 1
                    continue
                elif new_translated:
                    action = 'add'
                else:
                    logger.warning(
                        f"Place '{new_primary}' marked 'exists' but no match in glossary "
                        "and no translation provided; skipping"
                    )
                    continue
            elif action == 'update' and existing_entry is None:
                if new_translated:
                    action = 'add'
                else:
                    logger.warning(
                        f"Place '{new_primary}' marked 'update' but no match in glossary "
                        "and no translation provided; skipping"
                    )
                    continue

            if action == 'exists':
                # New schema: 'exists' carries `translated` but no aliases — just confirm presence.
                unchanged += 1
            elif action == 'update':
                if existing_primary != new_primary:
                    existing_alias_originals = {a['original'] for a in existing_entry.get('aliases', [])}
                    new_alias_originals = {a['original'] for a in new_aliases}
                    is_rename = (
                        new_primary not in existing_alias_originals
                        or existing_primary in new_alias_originals
                    )
                    if is_rename:
                        self._swap_primary(self.places, existing_primary, new_primary, existing_entry)
                        skip_originals = {new_primary}
                        tracking_key = new_primary
                    else:
                        skip_originals = {existing_primary}
                        tracking_key = existing_primary
                else:
                    skip_originals = {new_primary}
                    tracking_key = new_primary

                if new_translated:
                    existing_entry['translated'] = new_translated
                existing_entry['aliases'] = self._merge_aliases(
                    existing_entry.get('aliases', []),
                    new_aliases,
                    skip_originals=skip_originals,
                )
                updated += 1
                updated_primaries.add(tracking_key)
            else:  # add
                if not new_translated:
                    continue
                self.places[new_primary] = {
                    'translated': new_translated,
                    'aliases': new_aliases,
                }
                added += 1
                added_primaries.add(new_primary)

        merged_pairs = self._dedupe_store(self.places, kind='place')

        if added or updated or merged_pairs:
            logger.info(
                f"Updated places: {added} added, {updated} modified, "
                f"{unchanged} acknowledged, {merged_pairs} dedupe-merges"
            )
            self.save_places()

        return added_primaries, updated_primaries

    # ------------------------------------------------------------------ update: terms

    def update_terms(self, terms_data: List[Dict]) -> Tuple[set, set]:
        """Returns ``(added_primaries, updated_primaries)`` for revision gating."""
        added_primaries: set = set()
        updated_primaries: set = set()
        if not self.context_mode or not terms_data:
            return added_primaries, updated_primaries

        added = 0
        updated = 0
        unchanged = 0

        for term_info in terms_data:
            if not isinstance(term_info, dict):
                continue

            raw_action = term_info.get('action')
            action = (raw_action or '').strip().lower()
            if action not in ('add', 'update', 'exists'):
                logger.warning(
                    f"Term entry missing/invalid action ({raw_action!r}); defaulting to 'add'. "
                    f"Original: {term_info.get('original')!r}. Updates may be lost — model should emit action."
                )
                action = 'add'

            new_primary = (term_info.get('original') or '').strip()
            if not new_primary:
                continue

            new_translated = (term_info.get('translated') or '').strip()

            new_category_raw = (term_info.get('category') or '').strip().lower()
            new_category = new_category_raw if new_category_raw in self.VALID_TERM_CATEGORIES else ''

            new_aliases: List[Dict[str, str]] = []
            seen = set()
            for a in (term_info.get('aliases') or []):
                norm = _norm_alias(a)
                if not norm or norm['original'] == new_primary:
                    continue
                if norm['original'] in seen:
                    continue
                seen.add(norm['original'])
                new_aliases.append(norm)

            search_names = [new_primary] + [a['original'] for a in new_aliases]
            existing_primary, existing_entry = self._find_entry_by_any_name(self.terms, search_names)

            if action == 'add' and existing_entry is not None:
                existing_alias_originals = {a['original'] for a in existing_entry.get('aliases', [])}
                new_alias_originals = {a['original'] for a in new_aliases}
                rename_intent = (
                    existing_primary != new_primary
                    and (existing_primary in new_alias_originals
                         or new_primary not in existing_alias_originals)
                )
                if rename_intent:
                    action = 'update'
                elif existing_primary == new_primary and (new_alias_originals - existing_alias_originals):
                    action = 'update'
                else:
                    action = 'exists'
            elif action == 'exists' and existing_entry is None:
                matched_primary, matched_entry = self._find_entry_by_translated(
                    self.terms, new_translated
                )
                if matched_entry is not None and new_primary != matched_primary:
                    matched_alias_originals = {a['original'] for a in matched_entry.get('aliases', [])}
                    if new_primary not in matched_alias_originals:
                        matched_entry['aliases'].append(
                            {'original': new_primary, 'translated': new_translated}
                        )
                        updated += 1
                    else:
                        unchanged += 1
                    continue
                elif new_translated:
                    action = 'add'
                else:
                    logger.warning(
                        f"Term '{new_primary}' marked 'exists' but no match in glossary "
                        "and no translation provided; skipping"
                    )
                    continue
            elif action == 'update' and existing_entry is None:
                if new_translated:
                    action = 'add'
                else:
                    logger.warning(
                        f"Term '{new_primary}' marked 'update' but no match in glossary "
                        "and no translation provided; skipping"
                    )
                    continue

            if action == 'exists':
                # New schema: 'exists' carries `translated` but no aliases — just confirm presence.
                unchanged += 1
            elif action == 'update':
                if existing_primary != new_primary:
                    existing_alias_originals = {a['original'] for a in existing_entry.get('aliases', [])}
                    new_alias_originals = {a['original'] for a in new_aliases}
                    is_rename = (
                        new_primary not in existing_alias_originals
                        or existing_primary in new_alias_originals
                    )
                    if is_rename:
                        self._swap_primary(self.terms, existing_primary, new_primary, existing_entry)
                        skip_originals = {new_primary}
                        tracking_key = new_primary
                    else:
                        skip_originals = {existing_primary}
                        tracking_key = existing_primary
                else:
                    skip_originals = {new_primary}
                    tracking_key = new_primary

                if new_translated:
                    existing_entry['translated'] = new_translated
                if new_category:
                    existing_entry['category'] = new_category
                existing_entry['aliases'] = self._merge_aliases(
                    existing_entry.get('aliases', []),
                    new_aliases,
                    skip_originals=skip_originals,
                )
                updated += 1
                updated_primaries.add(tracking_key)
            else:  # add
                if not new_translated:
                    continue
                self.terms[new_primary] = {
                    'translated': new_translated,
                    'category': new_category or 'other',
                    'aliases': new_aliases,
                }
                added += 1
                added_primaries.add(new_primary)

        merged_pairs = self._dedupe_store(self.terms, kind='term')

        if added or updated or merged_pairs:
            logger.info(
                f"Updated terms: {added} added, {updated} modified, "
                f"{unchanged} acknowledged, {merged_pairs} dedupe-merges"
            )
            self.save_terms()

        return added_primaries, updated_primaries

    # ------------------------------------------------------------------ revisions

    def _iter_valid_revisions(
        self,
        store: "OrderedDict[str, Dict]",
        kind: str,
        revisions: List[Dict],
        added_primaries: set,
        updated_primaries: set,
    ):
        """Yield ``(primary, entry, action, rev)`` for each revision the model is
        permitted to apply. Logs a warning and skips otherwise.

        Permission rules (per the prompt contract):
          - Action must be 'update' or 'delete'.
          - Target must resolve to an entry the current batch added or updated.
          - 'delete' is further restricted to entries newly added in this batch
            (entries that were already in the glossary cannot be deleted via revisions).
        """
        revisable = added_primaries | updated_primaries
        for rev in revisions:
            if not isinstance(rev, dict):
                continue
            raw_action = rev.get('action')
            action = (raw_action or '').strip().lower()
            if action not in ('update', 'delete'):
                logger.warning(
                    f"{kind} revision missing/invalid action ({raw_action!r}); skipping"
                )
                continue
            original = (rev.get('original') or '').strip()
            if not original:
                continue
            existing_primary, existing_entry = self._find_entry_by_any_name(store, [original])
            if existing_primary is None:
                logger.warning(
                    f"{kind} revision targets unknown {original!r}; skipping"
                )
                continue
            if existing_primary not in revisable:
                logger.warning(
                    f"{kind} revision targets {existing_primary!r}, which was not "
                    "added/updated in this batch; ignoring per revision policy"
                )
                continue
            if action == 'delete' and existing_primary not in added_primaries:
                logger.warning(
                    f"{kind} revision tried to delete {existing_primary!r}, which was "
                    "modified but not newly added in this batch; ignoring (delete only "
                    "permitted for newly-added entries)"
                )
                continue
            yield existing_primary, existing_entry, action, rev

    @staticmethod
    def _collect_alias_list(rev: Dict, primary: str) -> List[Dict[str, str]]:
        """Normalise a revision's alias list (de-duped, primary excluded)."""
        out: List[Dict[str, str]] = []
        seen = set()
        for a in (rev.get('aliases') or []):
            norm = _norm_alias(a)
            if not norm:
                continue
            if norm['original'] == primary or norm['original'] in seen:
                continue
            seen.add(norm['original'])
            out.append(norm)
        return out

    def revise_characters(
        self,
        revisions: List[Dict],
        added_primaries: set,
        updated_primaries: set,
    ) -> None:
        if not self.context_mode or not revisions:
            return

        revised = 0
        deleted = 0
        for primary, entry, action, rev in self._iter_valid_revisions(
            self.characters, 'character', revisions, added_primaries, updated_primaries,
        ):
            if action == 'delete':
                self.characters.pop(primary, None)
                added_primaries.discard(primary)
                deleted += 1
                continue

            new_t = (rev.get('translated') or '').strip()
            if new_t:
                entry['translated'] = new_t
            new_g = (rev.get('gender') or '').strip().lower()
            if new_g in self.VALID_GENDERS:
                entry['gender'] = new_g
            if 'speech_style' in rev:
                entry['speech_style'] = (rev.get('speech_style') or '').strip()
            if isinstance(rev.get('aliases'), list):
                entry['aliases'] = self._merge_aliases(
                    entry.get('aliases', []),
                    self._collect_alias_list(rev, primary),
                    skip_originals=set(),
                )
            revised += 1

        if revised or deleted:
            merged_pairs = self._dedupe_store(self.characters, kind='character')
            logger.info(
                f"Character revisions: {revised} updated, {deleted} deleted, "
                f"{merged_pairs} dedupe-merges"
            )
            self.save_characters()

    def revise_places(
        self,
        revisions: List[Dict],
        added_primaries: set,
        updated_primaries: set,
    ) -> None:
        if not self.context_mode or not revisions:
            return

        revised = 0
        deleted = 0
        for primary, entry, action, rev in self._iter_valid_revisions(
            self.places, 'place', revisions, added_primaries, updated_primaries,
        ):
            if action == 'delete':
                self.places.pop(primary, None)
                added_primaries.discard(primary)
                deleted += 1
                continue

            new_t = (rev.get('translated') or '').strip()
            if new_t:
                entry['translated'] = new_t
            if isinstance(rev.get('aliases'), list):
                entry['aliases'] = self._merge_aliases(
                    entry.get('aliases', []),
                    self._collect_alias_list(rev, primary),
                    skip_originals=set(),
                )
            revised += 1

        if revised or deleted:
            merged_pairs = self._dedupe_store(self.places, kind='place')
            logger.info(
                f"Place revisions: {revised} updated, {deleted} deleted, "
                f"{merged_pairs} dedupe-merges"
            )
            self.save_places()

    def revise_terms(
        self,
        revisions: List[Dict],
        added_primaries: set,
        updated_primaries: set,
    ) -> None:
        if not self.context_mode or not revisions:
            return

        revised = 0
        deleted = 0
        for primary, entry, action, rev in self._iter_valid_revisions(
            self.terms, 'term', revisions, added_primaries, updated_primaries,
        ):
            if action == 'delete':
                self.terms.pop(primary, None)
                added_primaries.discard(primary)
                deleted += 1
                continue

            new_t = (rev.get('translated') or '').strip()
            if new_t:
                entry['translated'] = new_t
            new_cat = (rev.get('category') or '').strip().lower()
            if new_cat in self.VALID_TERM_CATEGORIES:
                entry['category'] = new_cat
            if isinstance(rev.get('aliases'), list):
                entry['aliases'] = self._merge_aliases(
                    entry.get('aliases', []),
                    self._collect_alias_list(rev, primary),
                    skip_originals=set(),
                )
            revised += 1

        if revised or deleted:
            merged_pairs = self._dedupe_store(self.terms, kind='term')
            logger.info(
                f"Term revisions: {revised} updated, {deleted} deleted, "
                f"{merged_pairs} dedupe-merges"
            )
            self.save_terms()

    # ------------------------------------------------------------------ update: notes

    def update_notes(
        self,
        notes_data: List[Dict],
        update_callback: Optional[Callable[[str], None]] = None,
    ) -> None:
        if not self.notes_mode or not notes_data:
            return

        for note_info in notes_data:
            if not isinstance(note_info, dict):
                continue

            action = (note_info.get('action') or 'add').lower()
            key = (note_info.get('key') or '').strip()
            if not key:
                continue

            if action in ('add', 'update'):
                category = (note_info.get('category') or '').strip().lower()
                rule = (note_info.get('rule') or '').strip()
                if not rule or category not in self.VALID_NOTE_CATEGORIES:
                    if update_callback:
                        update_callback(
                            f"Skipped note '{key}' — missing/invalid category or rule"
                        )
                    continue

                old = self.notes.get(key)
                self.notes[key] = {'category': category, 'rule': rule}
                if update_callback:
                    if old:
                        update_callback(
                            f"Updated note '{key}' [{category}]: {rule}"
                        )
                    else:
                        update_callback(
                            f"Added note '{key}' [{category}]: {rule}"
                        )
            elif action in ('delete', 'remove'):
                if key in self.notes:
                    removed = self.notes.pop(key)
                    if update_callback:
                        update_callback(
                            f"Removed note '{key}': {removed.get('rule', '')}"
                        )

        self.save_notes()

    # ------------------------------------------------------------------ dedupe

    def _entries_should_merge(
        self,
        primary1: str, entry1: Dict,
        primary2: str, entry2: Dict,
        kind: str,
    ) -> bool:
        """Decide if two entries refer to the same concept and should be merged.

        Strong evidence (any one):
        - Exact name overlap on primary or aliases — the canonical alias-link case,
          applied to all kinds.
        - For characters only: any shared `translated` value across primary or aliases
          AND no gender conflict. Catches cross-script alias duplicates (e.g., one
          entry has alias ゲン→Gen and another has alias 玄→Gen — same person, but
          different source-language forms).

        Places and terms only merge on exact name overlap.
        """
        if _entry_names(primary1, entry1) & _entry_names(primary2, entry2):
            return True

        if kind != 'character':
            return False

        g1 = entry1.get('gender', 'not_clear')
        g2 = entry2.get('gender', 'not_clear')
        if g1 != 'not_clear' and g2 != 'not_clear' and g1 != g2:
            return False

        return bool(_entry_translateds(entry1) & _entry_translateds(entry2))

    def _dedupe_store(self, store: "OrderedDict[str, Dict]", kind: str) -> int:
        """Walk pairs and merge any that should refer to the same concept.

        Returns the number of pairs merged. Keeps the earlier-inserted entry as the
        survivor; absorbs the later one's aliases and (for characters) any clearer
        gender / non-empty speech_style.
        """
        if not store:
            return 0

        merged_count = 0
        primaries = list(store.keys())
        i = 0
        while i < len(primaries):
            p1 = primaries[i]
            if p1 not in store:
                i += 1
                continue
            j = i + 1
            while j < len(primaries):
                p2 = primaries[j]
                if p2 not in store or p2 == p1:
                    j += 1
                    continue
                e1 = store[p1]
                e2 = store[p2]
                if self._entries_should_merge(p1, e1, p2, e2, kind=kind):
                    self._merge_into(store, p1, p2, kind=kind)
                    merged_count += 1
                j += 1
            i += 1
        return merged_count

    def _merge_into(
        self,
        store: "OrderedDict[str, Dict]",
        keep_primary: str,
        drop_primary: str,
        kind: str,
    ) -> None:
        keep = store[keep_primary]
        drop = store[drop_primary]

        # Bring drop_primary in as an alias if not already (using drop's translation)
        keep_aliases_originals = {a['original'] for a in keep.get('aliases', [])}
        if drop_primary not in keep_aliases_originals and drop_primary != keep_primary:
            keep.setdefault('aliases', []).append({
                'original': drop_primary,
                'translated': drop.get('translated', ''),
            })

        # Pull in all of drop's aliases
        new_aliases = list(drop.get('aliases', []))
        keep['aliases'] = self._merge_aliases(
            keep.get('aliases', []),
            new_aliases,
            skip_originals={keep_primary},
        )

        # Field-specific merges
        if kind == 'character':
            if keep.get('gender') == 'not_clear' and drop.get('gender') in ('male', 'female'):
                keep['gender'] = drop['gender']
            if not keep.get('speech_style') and drop.get('speech_style'):
                keep['speech_style'] = drop['speech_style']
        elif kind == 'term':
            if keep.get('category') == 'other' and drop.get('category') and drop['category'] != 'other':
                keep['category'] = drop['category']

        del store[drop_primary]

    # ------------------------------------------------------------------ render: prompts

    def _render_alias_attrs(self, alias: Dict[str, str]) -> str:
        return (
            f"original={quoteattr(alias.get('original', ''))} "
            f"translated={quoteattr(alias.get('translated', ''))}"
        )

    def _render_character(self, primary: str, entry: Dict) -> str:
        lines = ["  <character>"]
        lines.append(f"    <original>{escape(primary)}</original>")
        lines.append(f"    <translated>{escape(entry.get('translated', ''))}</translated>")
        lines.append(f"    <gender>{escape(entry.get('gender', 'not_clear'))}</gender>")
        aliases = entry.get('aliases', [])
        if aliases:
            lines.append("    <aliases>")
            for a in aliases:
                lines.append(f"      <alias {self._render_alias_attrs(a)}/>")
            lines.append("    </aliases>")
        speech = entry.get('speech_style', '')
        if speech:
            lines.append(f"    <speech_style>{escape(speech)}</speech_style>")
        lines.append("  </character>")
        return "\n".join(lines)

    def _render_place(self, primary: str, entry: Dict) -> str:
        lines = ["  <place>"]
        lines.append(f"    <original>{escape(primary)}</original>")
        lines.append(f"    <translated>{escape(entry.get('translated', ''))}</translated>")
        aliases = entry.get('aliases', [])
        if aliases:
            lines.append("    <aliases>")
            for a in aliases:
                lines.append(f"      <alias {self._render_alias_attrs(a)}/>")
            lines.append("    </aliases>")
        lines.append("  </place>")
        return "\n".join(lines)

    def _render_term(self, primary: str, entry: Dict) -> str:
        lines = ["  <term>"]
        lines.append(f"    <original>{escape(primary)}</original>")
        lines.append(f"    <translated>{escape(entry.get('translated', ''))}</translated>")
        lines.append(f"    <category>{escape(entry.get('category', 'other'))}</category>")
        aliases = entry.get('aliases', [])
        if aliases:
            lines.append("    <aliases>")
            for a in aliases:
                lines.append(f"      <alias {self._render_alias_attrs(a)}/>")
            lines.append("    </aliases>")
        lines.append("  </term>")
        return "\n".join(lines)

    def _render_note(self, key: str, entry: Dict) -> str:
        return (
            f"  <note key={quoteattr(key)} category={quoteattr(entry.get('category', ''))}>"
            f"{escape(entry.get('rule', ''))}</note>"
        )

    def get_character_prompt(self, source: Optional[Dict] = None) -> str:
        if not self.context_mode:
            return ""
        store = source if source is not None else self.characters
        if not store:
            return ""
        body = "\n".join(self._render_character(p, e) for p, e in store.items())
        return f"<characters>\n{body}\n</characters>"

    def get_place_prompt(self, source: Optional[Dict] = None) -> str:
        if not self.context_mode:
            return ""
        store = source if source is not None else self.places
        if not store:
            return ""
        body = "\n".join(self._render_place(p, e) for p, e in store.items())
        return f"<places>\n{body}\n</places>"

    def get_terms_prompt(self, source: Optional[Dict] = None) -> str:
        if not self.context_mode:
            return ""
        store = source if source is not None else self.terms
        if not store:
            return ""
        body = "\n".join(self._render_term(p, e) for p, e in store.items())
        return f"<terms>\n{body}\n</terms>"

    def get_notes_prompt(self, source: Optional[Dict] = None) -> str:
        if not self.notes_mode:
            return ""
        store = source if source is not None else self.notes
        if not store:
            return ""
        body = "\n".join(self._render_note(k, v) for k, v in store.items())
        return f"<notes>\n{body}\n</notes>"

    # ------------------------------------------------------------------ embedding/RAG (legacy hooks)

    def set_embedding_manager(
        self,
        embedding_manager: 'ContextEmbeddingManager',
        use_rag: bool = True
    ) -> None:
        self._embedding_manager = embedding_manager
        self._use_rag = use_rag

    def enable_rag(self, enabled: bool = True) -> None:
        self._use_rag = enabled and self._embedding_manager is not None

    @property
    def rag_enabled(self) -> bool:
        return self._use_rag and self._embedding_manager is not None

    def update_embeddings(self, force_rebuild: bool = False) -> tuple:
        if not self._embedding_manager:
            return (0, 0, 0)
        return self._embedding_manager.update_all_embeddings(
            self.characters,
            self.places,
            self.terms,
            force_rebuild=force_rebuild,
        )

    # ------------------------------------------------------------------ context filter

    def set_context_filter(
        self,
        context_filter: 'ContextFilter',
        enabled: bool = True,
        filter_characters: bool = False,
        filter_places: bool = True,
        filter_terms: bool = True
    ) -> None:
        self._context_filter = context_filter
        self._use_context_filter = enabled
        self._filter_characters = filter_characters
        self._filter_places = filter_places
        self._filter_terms = filter_terms

    def enable_context_filter(self, enabled: bool = True) -> None:
        self._use_context_filter = enabled and self._context_filter is not None

    @property
    def context_filter_enabled(self) -> bool:
        return self._use_context_filter and self._context_filter is not None

    def get_all_relevant_prompts(self, chunk_text: str) -> tuple:
        empty_details = {'characters': [], 'places': [], 'terms': []}

        if not self.context_mode:
            return ("", "", "", empty_details)

        if not self._use_context_filter or not self._context_filter:
            return (
                self.get_character_prompt(),
                self.get_place_prompt(),
                self.get_terms_prompt(),
                empty_details,
            )

        match_details = {'characters': [], 'places': [], 'terms': []}

        if self._filter_characters:
            relevant_chars, match_details['characters'] = self._context_filter.filter_characters(
                chunk_text, self.characters
            )
        else:
            relevant_chars = self.characters

        if self._filter_places:
            relevant_places, match_details['places'] = self._context_filter.filter_places(
                chunk_text, self.places
            )
        else:
            relevant_places = self.places

        if self._filter_terms:
            relevant_terms, match_details['terms'] = self._context_filter.filter_terms(
                chunk_text, self.terms
            )
        else:
            relevant_terms = self.terms

        return (
            self.get_character_prompt(relevant_chars),
            self.get_place_prompt(relevant_places),
            self.get_terms_prompt(relevant_terms),
            match_details,
        )
