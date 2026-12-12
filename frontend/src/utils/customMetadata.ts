/**
 * Lossless custom_metadata state management & taxonomy ID sanitization helpers (M-02, L-01).
 *
 * - Preserves non-string JSON types (boolean, number, null, array, nested object)
 *   for unedited or non-template custom_metadata keys (e.g. agent structured fields).
 * - Cleans up item-type-specific template fields when switching item_type so stale fields
 *   from another material category are never leaked into the submitted payload.
 * - Filters out deleted/stale collection_ids and tag_ids against the live taxonomy sets.
 */

import type { ItemType } from "../types/api";
import { CUSTOM_METADATA_TEMPLATES } from "./format";

export const ALL_CUSTOM_TEMPLATE_KEYS: ReadonlySet<string> = new Set(
  Object.values(CUSTOM_METADATA_TEMPLATES).flatMap((fields) =>
    (fields || []).map((f) => f.key),
  ),
);

export interface CustomMetadataFormState {
  /** Keys not belonging to any itemType template — preserved with exact original JSON types. */
  preservedNonTemplate: Record<string, unknown>;
  /** Original raw values for the active itemType's template keys (preserves non-string values unless edited). */
  initialTemplateRaw: Record<string, unknown>;
  /** String values bound to the active itemType's template text inputs. */
  templateDraft: Record<string, string>;
  /** Keys explicitly edited by the user in the current modal session. */
  dirtyTemplateKeys: Set<string>;
}

export function getTemplateKeysForItemType(itemType: ItemType): string[] {
  return (CUSTOM_METADATA_TEMPLATES[itemType] || []).map((f) => f.key);
}

function formatCustomFieldDraft(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "";
  return JSON.stringify(value);
}

/**
 * Initialize form custom_metadata state from an existing record (or empty for create).
 */
export function initCustomMetadataState(
  itemType: ItemType,
  rawMetadata?: Record<string, unknown> | null,
): CustomMetadataFormState {
  const source = rawMetadata || {};
  const preservedNonTemplate: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(source)) {
    if (!ALL_CUSTOM_TEMPLATE_KEYS.has(k)) {
      preservedNonTemplate[k] = v;
    }
  }

  const currentKeys = getTemplateKeysForItemType(itemType);
  const initialTemplateRaw: Record<string, unknown> = {};
  const templateDraft: Record<string, string> = {};
  for (const key of currentKeys) {
    if (Object.prototype.hasOwnProperty.call(source, key)) {
      initialTemplateRaw[key] = source[key];
      templateDraft[key] = formatCustomFieldDraft(source[key]);
    }
  }

  return {
    preservedNonTemplate,
    initialTemplateRaw,
    templateDraft,
    dirtyTemplateKeys: new Set<string>(),
  };
}

/**
 * Transition custom_metadata state when user switches itemType mid-form.
 * Drops template inputs belonging to the previous itemType while preserving non-template keys.
 * If switching back to the original editing itemType, restores its original template values.
 */
export function switchCustomMetadataItemType(
  prevState: CustomMetadataFormState,
  nextItemType: ItemType,
  editingOriginal?: { item_type: ItemType; custom_metadata?: Record<string, unknown> | null } | null,
): CustomMetadataFormState {
  const nextKeys = getTemplateKeysForItemType(nextItemType);
  const initialTemplateRaw: Record<string, unknown> = {};
  const templateDraft: Record<string, string> = {};

  if (editingOriginal && editingOriginal.item_type === nextItemType && editingOriginal.custom_metadata) {
    for (const key of nextKeys) {
      if (Object.prototype.hasOwnProperty.call(editingOriginal.custom_metadata, key)) {
        const val = editingOriginal.custom_metadata[key];
        initialTemplateRaw[key] = val;
        templateDraft[key] = formatCustomFieldDraft(val);
      }
    }
  }

  return {
    preservedNonTemplate: { ...prevState.preservedNonTemplate },
    initialTemplateRaw,
    templateDraft,
    dirtyTemplateKeys: new Set<string>(),
  };
}

/**
 * Build final custom_metadata payload with full JSON type fidelity.
 */
export function buildCustomMetadataPayload(
  itemType: ItemType,
  state: CustomMetadataFormState,
): Record<string, unknown> {
  const out: Record<string, unknown> = { ...state.preservedNonTemplate };
  const currentKeys = getTemplateKeysForItemType(itemType);

  for (const key of currentKeys) {
    if (state.dirtyTemplateKeys.has(key)) {
      const trimmed = (state.templateDraft[key] ?? "").trim();
      if (trimmed) {
        out[key] = trimmed;
      }
    } else if (Object.prototype.hasOwnProperty.call(state.initialTemplateRaw, key)) {
      const orig = state.initialTemplateRaw[key];
      if (typeof orig === "string") {
        if (orig.trim()) out[key] = orig.trim();
      } else if (orig !== undefined) {
        out[key] = orig;
      }
    }
  }

  return out;
}

/**
 * Keep only IDs that still exist in the current taxonomy collection/tag set (M-02).
 */
export function filterValidTaxonomyIds(
  ids: readonly string[],
  validIdSet: ReadonlySet<string>,
): string[] {
  const seen = new Set<string>();
  const filtered: string[] = [];
  for (const id of ids) {
    if (validIdSet.has(id) && !seen.has(id)) {
      seen.add(id);
      filtered.push(id);
    }
  }
  return filtered;
}
