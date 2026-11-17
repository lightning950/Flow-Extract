/**
 * Persistence helper for Queue Preferences (sortBy & activeFilters).
 * Stored under: flowextract_queue_prefs_v1
 *
 * Rules:
 * - Tab is never persisted (app always opens on Review).
 * - sortBy is nullable: null = use tab default. Only persisted if explicitly chosen by user.
 * - Stale filter values no longer present in dataset are safely dropped on load.
 * - All reads/writes wrapped in try/catch.
 */

import { DEFAULT_FILTER_STATE, type FilterState } from '../types/index.ts';

export type SortOption =
  | 'CONFIDENCE_ASC'
  | 'IMPORTED_DESC'
  | 'DATE_DESC'
  | 'DATE_ASC'
  | 'AMOUNT_DESC'
  | 'AMOUNT_ASC'
  | 'VENDOR_ASC';

export const VALID_SORT_OPTIONS: readonly SortOption[] = [
  'CONFIDENCE_ASC',
  'IMPORTED_DESC',
  'DATE_DESC',
  'DATE_ASC',
  'AMOUNT_DESC',
  'AMOUNT_ASC',
  'VENDOR_ASC',
];

export const STORAGE_KEY = 'flowextract_queue_prefs_v1';

export interface QueuePreferences {
  sortBy: SortOption | null;
  activeFilters: FilterState;
}

/**
 * Returns default sort for a given queue tab:
 * Review (NEEDS_REVIEW) -> 'CONFIDENCE_ASC' (Lowest confidence first)
 * Others (APPROVED, REJECTED, ALL) -> 'DATE_DESC' (Date newest)
 */
export function getTabDefaultSort(statusTab: string): SortOption {
  return statusTab === 'NEEDS_REVIEW' ? 'CONFIDENCE_ASC' : 'DATE_DESC';
}

/**
 * Sanitizes filter state against current available dataset, dropping stale values.
 */
export function sanitizeFilterState(
  raw: any,
  availableVendors?: string[],
  availableCurrencies?: string[]
): FilterState {
  if (!raw || typeof raw !== 'object') {
    return { ...DEFAULT_FILTER_STATE };
  }

  const dateBasis = raw.dateBasis === 'imported_at' ? 'imported_at' : 'invoice_date';
  const datePreset = [
    'all',
    'this_month',
    'last_month',
    'last_3_months',
    'custom',
  ].includes(raw.datePreset)
    ? raw.datePreset
    : 'all';

  let vendors: string[] = [];
  if (Array.isArray(raw.vendors)) {
    vendors = raw.vendors.filter((v: any) => typeof v === 'string' && v.trim() !== '');
    if (availableVendors && availableVendors.length > 0) {
      const vendorSet = new Set(availableVendors);
      vendors = vendors.filter((v) => vendorSet.has(v));
    }
  }

  let currency = 'ALL';
  if (typeof raw.currency === 'string' && raw.currency.trim() !== '') {
    const curUpper = raw.currency.trim().toUpperCase();
    if (availableCurrencies && availableCurrencies.length > 0) {
      const currSet = new Set(availableCurrencies.map((c) => c.toUpperCase()));
      if (currSet.has(curUpper)) {
        currency = curUpper;
      }
    } else {
      currency = curUpper;
    }
  }

  const customStartDate = typeof raw.customStartDate === 'string' ? raw.customStartDate : '';
  const customEndDate = typeof raw.customEndDate === 'string' ? raw.customEndDate : '';
  const minAmount = typeof raw.minAmount === 'string' ? raw.minAmount : '';
  const maxAmount = typeof raw.maxAmount === 'string' ? raw.maxAmount : '';

  return {
    dateBasis,
    datePreset,
    customStartDate,
    customEndDate,
    vendors,
    currency,
    minAmount,
    maxAmount,
  };
}

/**
 * Loads preferences from localStorage, validating schema and sanitizing filters.
 */
export function loadQueuePreferences(
  availableVendors?: string[],
  availableCurrencies?: string[]
): QueuePreferences {
  try {
    const item = localStorage.getItem(STORAGE_KEY);
    if (!item) {
      return { sortBy: null, activeFilters: { ...DEFAULT_FILTER_STATE } };
    }

    const parsed = JSON.parse(item);
    if (!parsed || typeof parsed !== 'object') {
      return { sortBy: null, activeFilters: { ...DEFAULT_FILTER_STATE } };
    }

    let sortBy: SortOption | null = null;
    if (parsed.sortBy && VALID_SORT_OPTIONS.includes(parsed.sortBy)) {
      sortBy = parsed.sortBy;
    }

    const activeFilters = sanitizeFilterState(
      parsed.activeFilters,
      availableVendors,
      availableCurrencies
    );

    return { sortBy, activeFilters };
  } catch {
    return { sortBy: null, activeFilters: { ...DEFAULT_FILTER_STATE } };
  }
}

/**
 * Safely persists sortBy and activeFilters to localStorage.
 */
export function saveQueuePreferences(prefs: {
  sortBy: SortOption | null;
  activeFilters: FilterState;
}): void {
  try {
    const payload = {
      sortBy: prefs.sortBy && VALID_SORT_OPTIONS.includes(prefs.sortBy) ? prefs.sortBy : null,
      activeFilters: prefs.activeFilters,
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // Graceful ignore of storage quota / privacy mode exceptions
  }
}
