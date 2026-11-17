/**
 * FlowExtract Filter Engine
 * 
 * Filter Semantics:
 * - Values within the same field are evaluated with OR logic.
 *   (e.g., vendor: ["Anbagam...", "Anthropic, PBC"] -> matches if invoice vendor is either one)
 * - Different fields are combined with AND logic.
 *   (e.g., vendor matches AND currency matches AND date matches AND amount matches)
 * - Active filters are represented as Record<string, string[]> mapping fieldKey -> string[].
 */

import React from 'react';
import type { InvoiceSummaryItem, FilterState } from '../types/index.ts';
import { formatDisplayDate, formatMoney } from './format.ts';

export type FilterFieldKey = 'vendor' | 'currency' | 'date' | 'amount';
export type ActiveFilters = Record<string, string[]>;

export type MatchedField =
  | 'vendor_name'
  | 'invoice_number'
  | 'vendor_gstin'
  | 'customer_gstin'
  | 'total'
  | 'invoice_date'
  | 'id';

export interface InvoiceMatchResult {
  matched: boolean;
  field?: MatchedField;
  matchedValue?: string;
  matchedLabel?: string;
}

export interface HighlightSegment {
  text: string;
  isMatch: boolean;
}

/**
 * Splits text into highlighted / non-highlighted segments safely.
 * Escapes regex special characters in the query.
 * If query doesn't appear in text (e.g. normalized match), returns full text without highlighting.
 */
export function splitHighlight(text: string, query: string): HighlightSegment[] {
  if (!text) return [];
  if (!query) return [{ text, isMatch: false }];
  const trimmed = query.trim();
  if (!trimmed) return [{ text, isMatch: false }];

  const escaped = trimmed.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  try {
    const regex = new RegExp(`(${escaped})`, 'i');
    if (!regex.test(text)) {
      return [{ text, isMatch: false }];
    }
    const parts = text.split(new RegExp(`(${escaped})`, 'gi'));
    const lowerTrimmed = trimmed.toLowerCase();
    return parts
      .filter((p) => p.length > 0)
      .map((part) => ({
        text: part,
        isMatch: part.toLowerCase() === lowerTrimmed,
      }));
  } catch {
    return [{ text, isMatch: false }];
  }
}

/**
 * Renders highlighted text as safe React nodes without HTML injection.
 */
export function renderHighlightedText(text: string, query: string): React.ReactNode {
  const segments = splitHighlight(text, query);
  if (segments.length === 0) return text;
  if (segments.length === 1 && !segments[0].isMatch) {
    return text;
  }
  return segments.map((seg, i) =>
    seg.isMatch
      ? React.createElement('mark', { key: i, className: 'match-highlight' }, seg.text)
      : seg.text
  );
}

export interface FilterChipData {
  fieldKey: string;
  fieldLabel: string;
  displayValue: string;
  fullTooltip: string;
  valueCount: number;
}

export function getDateRangeForPreset(preset: string): { start: string; end: string } | null {
  const now = new Date();
  const year = now.getFullYear();
  const month = now.getMonth();

  const pad = (n: number) => String(n).padStart(2, '0');
  const formatISO = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

  if (preset === 'this_month') {
    const start = new Date(year, month, 1);
    const end = new Date(year, month + 1, 0);
    return { start: formatISO(start), end: formatISO(end) };
  }

  if (preset === 'last_month') {
    const start = new Date(year, month - 1, 1);
    const end = new Date(year, month, 0);
    return { start: formatISO(start), end: formatISO(end) };
  }

  if (preset === 'last_3_months') {
    const start = new Date(year, month - 2, 1);
    const end = new Date(year, month + 1, 0);
    return { start: formatISO(start), end: formatISO(end) };
  }

  return null;
}

/**
 * Checks if a date matches any date constraint in the array (OR logic).
 * Supported value formats:
 * - preset names: 'this_month', 'last_month', 'last_3_months'
 * - custom range: 'custom:YYYY-MM-DD:YYYY-MM-DD' (or 'custom:YYYY-MM-DD:' / 'custom::YYYY-MM-DD')
 */
export function matchesDateConstraint(
  rawDateStr: string | null | undefined,
  dateConstraints: string[]
): boolean {
  if (!dateConstraints || dateConstraints.length === 0) return true;
  if (!rawDateStr) return false;

  const dateIso = rawDateStr.slice(0, 10);

  return dateConstraints.some((constraint) => {
    if (constraint.startsWith('custom:')) {
      const parts = constraint.replace('custom:', '').split(':');
      const start = parts[0]?.trim();
      const end = parts[1]?.trim();
      if (start && dateIso < start) return false;
      if (end && dateIso > end) return false;
      return true;
    }

    const range = getDateRangeForPreset(constraint);
    if (range) {
      if (range.start && dateIso < range.start) return false;
      if (range.end && dateIso > range.end) return false;
      return true;
    }

    return true;
  });
}

/**
 * Checks if an invoice amount matches any amount constraint in the array (OR logic).
 * Constraints format:
 * - 'range:MIN:MAX' (e.g. 'range:100:500', 'range:100:', 'range::500')
 */
export function matchesAmountConstraint(
  total: number | null | undefined,
  amountConstraints: string[]
): boolean {
  if (!amountConstraints || amountConstraints.length === 0) return true;
  const amt = total ?? 0;

  return amountConstraints.some((constraint) => {
    if (constraint.startsWith('range:')) {
      const parts = constraint.replace('range:', '').split(':');
      const minStr = parts[0]?.trim();
      const maxStr = parts[1]?.trim();
      if (minStr) {
        const min = parseFloat(minStr);
        if (!isNaN(min) && amt < min) return false;
      }
      if (maxStr) {
        const max = parseFloat(maxStr);
        if (!isNaN(max) && amt > max) return false;
      }
      return true;
    }
    return true;
  });
}

/**
 * Evaluates whether an invoice matches all active filters, status tab, and search query.
 * Returns { matched: boolean, field?: MatchedField, matchedValue?: string, matchedLabel?: string }
 */
export function matchesInvoice(
  item: InvoiceSummaryItem,
  statusTab: string,
  activeFilters: ActiveFilters,
  searchText: string = '',
  dateBasis: 'invoice_date' | 'imported_at' = 'invoice_date'
): InvoiceMatchResult {
  // 1. Status Tab (Review / Passed / Rejected / All)
  if (statusTab === 'NEEDS_REVIEW' && (item.rejected || !item.needs_review)) return { matched: false };
  if (statusTab === 'APPROVED' && (item.rejected || item.needs_review)) return { matched: false };
  if (statusTab === 'REJECTED' && !item.rejected) return { matched: false };

  let matchedField: MatchedField | undefined;
  let matchedValue: string | undefined;
  let matchedLabel: string | undefined;

  // 2. Search Text (case-insensitive substring match)
  const cleanSearch = searchText.trim().toLowerCase();
  if (cleanSearch) {
    // 2a. Vendor name
    if ((item.vendor_name || '').toLowerCase().includes(cleanSearch)) {
      matchedField = 'vendor_name';
      matchedValue = item.vendor_name || '';
      matchedLabel = 'Vendor match';
    }
    // 2b. Invoice number
    else if ((item.invoice_number || '').toLowerCase().includes(cleanSearch)) {
      matchedField = 'invoice_number';
      matchedValue = item.invoice_number || '';
      matchedLabel = 'Invoice # match';
    }
    // 2c. Vendor GSTIN (normalized comparison: uppercase + whitespace stripped)
    else {
      const searchGstin = cleanSearch.toUpperCase().replace(/\s+/g, '');
      const rawVGstin = item.vendor_gstin || '';
      const cleanVGstin = rawVGstin.toUpperCase().replace(/\s+/g, '');
      if (rawVGstin && cleanVGstin.includes(searchGstin)) {
        matchedField = 'vendor_gstin';
        matchedValue = rawVGstin;
        matchedLabel = 'GSTIN match';
      }
      // 2d. Customer GSTIN
      else {
        const rawCGstin = item.customer_gstin || '';
        const cleanCGstin = rawCGstin.toUpperCase().replace(/\s+/g, '');
        if (rawCGstin && cleanCGstin.includes(searchGstin)) {
          matchedField = 'customer_gstin';
          matchedValue = rawCGstin;
          matchedLabel = 'GSTIN match';
        }
        // 2e. Amount matching (strip commas, spaces, currency symbols like ₹, $, RM, €, £, INR, USD, etc.)
        else {
          const searchAmountClean = cleanSearch.replace(/[₹$€£\s,]|rm|inr|usd|myr|eur/gi, '');
          let isAmtMatch = false;
          if (searchAmountClean.length >= 3 && /^\d+(\.\d+)?$/.test(searchAmountClean)) {
            if (item.total !== null && item.total !== undefined) {
              const totalStr = String(item.total);
              const totalFixed = item.total.toFixed(2);
              if (totalStr.includes(searchAmountClean) || totalFixed.includes(searchAmountClean)) {
                isAmtMatch = true;
                matchedField = 'total';
                matchedValue = formatMoney(item.total, item.currency);
                matchedLabel = 'Amount match';
              }
            }
          }

          // 2f. Date matching (displayed format "17 Oct 2025", raw format, and ISO YYYY-MM-DD)
          if (!isAmtMatch) {
            const dispDate = item.invoice_date ? formatDisplayDate(item.invoice_date) : '';
            const rawDate = item.raw_invoice_date || '';
            const isoDate = item.invoice_date || '';

            if (dispDate && dispDate.toLowerCase().includes(cleanSearch)) {
              matchedField = 'invoice_date';
              matchedValue = dispDate;
              matchedLabel = 'Date match';
            } else if (rawDate && rawDate.toLowerCase().includes(cleanSearch)) {
              matchedField = 'invoice_date';
              matchedValue = rawDate;
              matchedLabel = 'Date match';
            } else if (isoDate && isoDate.toLowerCase().includes(cleanSearch)) {
              matchedField = 'invoice_date';
              matchedValue = dispDate || isoDate;
              matchedLabel = 'Date match';
            } else if (item.id.toLowerCase().includes(cleanSearch)) {
              matchedField = 'id';
              matchedValue = item.id;
              matchedLabel = 'ID match';
            } else {
              return { matched: false };
            }
          }
        }
      }
    }
  }

  // 3. Active Filters (Different fields are AND; values within field are OR)
  for (const [fieldKey, values] of Object.entries(activeFilters)) {
    if (!values || values.length === 0) continue;

    if (fieldKey === 'vendor') {
      const matched = values.some((v) => v === item.vendor_name);
      if (!matched) return { matched: false };
    } else if (fieldKey === 'currency') {
      const itemCurr = (item.currency || 'INR').toUpperCase();
      const matched = values.some((c) => c.toUpperCase() === itemCurr);
      if (!matched) return { matched: false };
    } else if (fieldKey === 'date') {
      const rawDate = dateBasis === 'imported_at' ? item.imported_at : item.invoice_date;
      if (!matchesDateConstraint(rawDate, values)) return { matched: false };
    } else if (fieldKey === 'amount') {
      if (!matchesAmountConstraint(item.total, values)) return { matched: false };
    }
  }

  return {
    matched: true,
    field: matchedField,
    matchedValue,
    matchedLabel,
  };
}

/**
 * Pure filter function over an invoice list.
 */
export function filterInvoices(
  items: InvoiceSummaryItem[],
  statusTab: string,
  activeFilters: ActiveFilters,
  searchText: string = '',
  dateBasis: 'invoice_date' | 'imported_at' = 'invoice_date'
): InvoiceSummaryItem[] {
  return items.filter((item) =>
    matchesInvoice(item, statusTab, activeFilters, searchText, dateBasis).matched
  );
}

/**
 * Returns humanized field metadata and formatted labels for chip rendering:
 * - Label format: muted field name + bold value.
 * - 1 value: show it.
 * - 2+ values: show first value + "+N"
 * - Full value list for the tooltip.
 */
export function getChipDataForField(fieldKey: string, values: string[]): FilterChipData | null {
  if (!values || values.length === 0) return null;

  const fieldLabels: Record<string, string> = {
    vendor: 'Vendor',
    currency: 'Currency',
    date: 'Date',
    amount: 'Amount',
  };

  const fieldLabel = fieldLabels[fieldKey] || fieldKey;

  const formatSingleValue = (val: string): string => {
    if (fieldKey === 'date') {
      if (val === 'this_month') return 'This month';
      if (val === 'last_month') return 'Last month';
      if (val === 'last_3_months') return 'Last 3 months';
      if (val.startsWith('custom:')) {
        const parts = val.replace('custom:', '').split(':');
        const s = parts[0] ? formatDisplayDate(parts[0]) : '';
        const e = parts[1] ? formatDisplayDate(parts[1]) : '';
        if (s && e) return `${s} – ${e}`;
        if (s) return `From ${s}`;
        if (e) return `Until ${e}`;
        return 'Custom range';
      }
      return val;
    }

    if (fieldKey === 'amount') {
      if (val.startsWith('range:')) {
        const parts = val.replace('range:', '').split(':');
        const min = parts[0]?.trim();
        const max = parts[1]?.trim();
        if (min && max) return `${min} – ${max}`;
        if (min) return `Min: ${min}`;
        if (max) return `Max: ${max}`;
        return 'Any amount';
      }
      return val;
    }

    return val;
  };

  const formattedValues = values.map(formatSingleValue);
  const firstValue = formattedValues[0];
  const valueCount = formattedValues.length;

  let displayValue = firstValue;
  if (valueCount > 1) {
    displayValue = `${firstValue} +${valueCount - 1}`;
  }

  const fullTooltip = formattedValues.join(', ');

  return {
    fieldKey,
    fieldLabel,
    displayValue,
    fullTooltip,
    valueCount,
  };
}

/**
 * Converts form FilterState to canonical ActiveFilters (field -> string[]).
 */
export function filterStateToActiveFilters(state: FilterState): ActiveFilters {
  const active: ActiveFilters = {};

  if (state.vendors && state.vendors.length > 0) {
    active.vendor = [...state.vendors];
  }

  if (state.currency && state.currency !== 'ALL') {
    active.currency = [state.currency];
  }

  if (state.datePreset === 'custom') {
    const s = state.customStartDate?.trim() || '';
    const e = state.customEndDate?.trim() || '';
    if (s || e) {
      active.date = [`custom:${s}:${e}`];
    }
  } else if (state.datePreset && state.datePreset !== 'all') {
    active.date = [state.datePreset];
  }

  const min = state.minAmount?.trim() || '';
  const max = state.maxAmount?.trim() || '';
  if (min || max) {
    active.amount = [`range:${min}:${max}`];
  }

  return active;
}

/**
 * Updates form FilterState when an entire field is removed.
 */
export function removeFieldFromFilterState(state: FilterState, fieldKey: string): FilterState {
  if (fieldKey === 'vendor') {
    return { ...state, vendors: [] };
  }
  if (fieldKey === 'currency') {
    return { ...state, currency: 'ALL' };
  }
  if (fieldKey === 'date') {
    return { ...state, datePreset: 'all', customStartDate: '', customEndDate: '' };
  }
  if (fieldKey === 'amount') {
    return { ...state, minAmount: '', maxAmount: '' };
  }
  return state;
}

export interface RemovalSuggestion {
  kind: 'filter' | 'search';
  field?: string;
  label: string;
  valueLabel: string;
  resultCount: number;
}

/**
 * Computes single-constraint removal suggestions when result count is 0.
 *
 * Algorithm:
 * 1. Verifies current result count === 0.
 * 2. Evaluates count when removing each active filter field independently.
 * 3. Evaluates count when clearing search text independently.
 * 4. Filters to candidates where resultCount > 0, sorts descending by count, and caps at 3.
 * 5. Uses a lightweight bounded cache keyed by input parameters to avoid recomputation.
 */
const suggestionCache = new Map<string, RemovalSuggestion[]>();

export function getRemovalSuggestions(
  items: InvoiceSummaryItem[],
  statusTab: string,
  activeFilters: ActiveFilters,
  searchText: string = '',
  dateBasis: 'invoice_date' | 'imported_at' = 'invoice_date'
): RemovalSuggestion[] {
  // If there are results, no suggestions needed
  const currentCount = filterInvoices(items, statusTab, activeFilters, searchText, dateBasis).length;
  if (currentCount > 0) return [];

  // Generate deterministic cache key
  const activeKeys = Object.keys(activeFilters).sort();
  const serializedFilters = activeKeys
    .filter((k) => activeFilters[k]?.length > 0)
    .map((k) => `${k}=${activeFilters[k].join(',')}`)
    .join('&');
  const cacheKey = `${items.length}:${statusTab}:${serializedFilters}:${searchText.trim()}:${dateBasis}`;

  if (suggestionCache.has(cacheKey)) {
    return suggestionCache.get(cacheKey)!;
  }

  const suggestions: RemovalSuggestion[] = [];

  // 1. Evaluate removing each active filter field one at a time
  for (const fieldKey of activeKeys) {
    if (!activeFilters[fieldKey] || activeFilters[fieldKey].length === 0) continue;

    const relaxedFilters: ActiveFilters = { ...activeFilters };
    delete relaxedFilters[fieldKey];

    const relaxedCount = filterInvoices(items, statusTab, relaxedFilters, searchText, dateBasis).length;
    if (relaxedCount > 0) {
      const chipData = getChipDataForField(fieldKey, activeFilters[fieldKey]);
      const fieldName = chipData?.fieldLabel || fieldKey;
      const valName = chipData?.displayValue || activeFilters[fieldKey].join(', ');
      suggestions.push({
        kind: 'filter',
        field: fieldKey,
        label: `${fieldName}: ${valName}`,
        valueLabel: valName,
        resultCount: relaxedCount,
      });
    }
  }

  // 2. Evaluate removing search text if non-empty
  const cleanSearch = searchText.trim();
  if (cleanSearch.length > 0) {
    const relaxedCount = filterInvoices(items, statusTab, activeFilters, '', dateBasis).length;
    if (relaxedCount > 0) {
      const displaySearch = cleanSearch.length > 20 ? cleanSearch.slice(0, 20) + '…' : cleanSearch;
      suggestions.push({
        kind: 'search',
        label: `Search "${displaySearch}"`,
        valueLabel: `"${displaySearch}"`,
        resultCount: relaxedCount,
      });
    }
  }

  // 3. Sort by resultCount descending and cap at 3
  suggestions.sort((a, b) => b.resultCount - a.resultCount);
  const result = suggestions.slice(0, 3);

  // Keep cache bounded
  if (suggestionCache.size > 100) {
    suggestionCache.clear();
  }
  suggestionCache.set(cacheKey, result);

  return result;
}
