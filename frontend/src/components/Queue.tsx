import React, { useState, useMemo, useEffect, useRef } from 'react';
import type { InvoiceSummaryItem, FilterState, InvoiceDetailResponse } from '../types';
import type { BulkUploadState } from '../utils/uploadQueue';
import type { WorkspaceJobItem } from '../api/client';
import { DEFAULT_FILTER_STATE } from '../types';
import { formatMoney, parseInvoiceTimestamp, formatDisplayDate, getMonthGroupHeader } from '../utils/format';
import { FilterPopover } from './FilterPopover';
import { FilterChip } from './FilterChip';
import {
  filterInvoices,
  matchesInvoice,
  renderHighlightedText,
  filterStateToActiveFilters,
  removeFieldFromFilterState,
  getChipDataForField,
  getRemovalSuggestions,
  getDateRangeForPreset,
  type RemovalSuggestion,
} from '../utils/filterEngine';
import {
  type SortOption,
  getTabDefaultSort,
  loadQueuePreferences,
  saveQueuePreferences,
  sanitizeFilterState,
} from '../utils/persistence';

export type { SortOption };

/**
 * Compares currencies for grouped amount sorting:
 * 1. INR first
 * 2. Other currencies alphabetically (EUR, USD, etc.)
 * 3. Null / empty / missing currency last
 */
function compareCurrencies(currA?: string | null, currB?: string | null): number {
  const cA = (currA || '').trim().toUpperCase();
  const cB = (currB || '').trim().toUpperCase();

  const getRank = (c: string) => {
    if (!c) return 2;
    if (c === 'INR') return 0;
    return 1;
  };

  const rankA = getRank(cA);
  const rankB = getRank(cB);

  if (rankA !== rankB) {
    return rankA - rankB;
  }

  if (rankA === 1) {
    const codeDiff = cA.localeCompare(cB);
    if (codeDiff !== 0) return codeDiff;
  }

  return 0;
}

interface QueueProps {
  invoices: InvoiceSummaryItem[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  isLoading: boolean;
  filter: string;
  onFilterChange: (f: string) => void;
  bulkState: BulkUploadState;
  recentlyFinishedIds: Set<string>;
  onFilteredIdsChange?: (ids: Set<string>) => void;
  onVisibleIdsChange?: (ids: string[]) => void;
  targetDocToShow?: InvoiceDetailResponse | null;
  onTargetDocHandled?: () => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  jobs?: WorkspaceJobItem[];
  onRetryJob?: (jobId: string) => void;
}

export const Queue: React.FC<QueueProps> = ({
  invoices,
  selectedId,
  onSelect,
  isLoading,
  filter,
  onFilterChange,
  bulkState,
  recentlyFinishedIds,
  onFilteredIdsChange,
  onVisibleIdsChange,
  targetDocToShow,
  onTargetDocHandled,
  isCollapsed = false,
  onToggleCollapse,
  jobs = [],
  onRetryJob,
}) => {
  const [search, setSearch] = useState('');
  const [isSearchFocused, setIsSearchFocused] = useState(false);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const [userSortBy, setUserSortBy] = useState<SortOption | null>(() => {
    return loadQueuePreferences().sortBy;
  });
  const [activeFilters, setActiveFilters] = useState<FilterState>(() => {
    return loadQueuePreferences().activeFilters;
  });
  const [isFilterOpen, setIsFilterOpen] = useState(false);
  const [focusField, setFocusField] = useState<string | null>(null);
  const [isFiltering, setIsFiltering] = useState(false);
  const frozenOrderRef = useRef<Map<string, number> | null>(null);
  const prevSortDuringImportRef = useRef<SortOption | null>(userSortBy);

  // Compute effective sort: user choice if specified, otherwise tab-specific default
  const effectiveSort: SortOption = userSortBy ?? getTabDefaultSort(filter);

  const handleSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      setSearch('');
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      const firstItem = document.querySelector('.list .row') as HTMLElement | null;
      firstItem?.focus();
    }
  };

  const availableCurrencies = useMemo(() => {
    const set = new Set<string>();
    invoices.forEach((i) => {
      if (i.currency) set.add(i.currency.toUpperCase());
      else set.add('INR');
    });
    return Array.from(set).sort();
  }, [invoices]);

  const availableVendors = useMemo(() => {
    const set = new Set<string>();
    invoices.forEach((i) => {
      if (i.vendor_name && i.vendor_name.trim()) set.add(i.vendor_name.trim());
    });
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [invoices]);

  // On invoice list load/update: drop stale persisted filter values that no longer exist in data
  useEffect(() => {
    if (invoices.length > 0) {
      setActiveFilters((prev) => sanitizeFilterState(prev, availableVendors, availableCurrencies));
    }
  }, [availableVendors, availableCurrencies, invoices.length]);

  // Persist preferences (sortBy & activeFilters) whenever they change
  useEffect(() => {
    saveQueuePreferences({ sortBy: userSortBy, activeFilters });
  }, [userSortBy, activeFilters]);

  const activeFiltersMap = useMemo(() => {
    return filterStateToActiveFilters(activeFilters);
  }, [activeFilters]);

  const chipItems = useMemo(() => {
    return Object.entries(activeFiltersMap)
      .map(([fieldKey, values]) => getChipDataForField(fieldKey, values))
      .filter((c): c is NonNullable<typeof c> => Boolean(c));
  }, [activeFiltersMap]);

  // The "Filter" button badge shows the number of active fields (must equal chip count)
  const activeFilterCount = chipItems.length;

  const handleChipClick = (fieldKey: string) => {
    setFocusField(fieldKey);
    setIsFilterOpen(true);
  };

  const handleApplyFilters = (next: FilterState) => {
    setIsFiltering(true);
    setActiveFilters(next);
    setTimeout(() => {
      setIsFiltering(false);
    }, 180);
  };

  const handleChipRemove = (fieldKey: string) => {
    setIsFiltering(true);
    setActiveFilters((prev) => removeFieldFromFilterState(prev, fieldKey));
    setTimeout(() => {
      setIsFiltering(false);
    }, 180);
  };

  const handleClearAllFilters = () => {
    setIsFiltering(true);
    setActiveFilters(DEFAULT_FILTER_STATE);
    setSearch('');
    setTimeout(() => {
      setIsFiltering(false);
    }, 180);
  };

  const filtered = useMemo(() => {
    return filterInvoices(
      invoices,
      filter,
      activeFiltersMap,
      search,
      activeFilters.dateBasis
    );
  }, [invoices, filter, activeFiltersMap, search, activeFilters.dateBasis]);

  useEffect(() => {
    if (onFilteredIdsChange) {
      onFilteredIdsChange(new Set(filtered.map((item) => item.id)));
    }
  }, [filtered, onFilteredIdsChange]);

  const isImportRunning = bulkState.status === 'running';

  const removalSuggestions = useMemo(() => {
    if (filtered.length > 0 || isImportRunning) return [];
    return getRemovalSuggestions(
      invoices,
      filter,
      activeFiltersMap,
      search,
      activeFilters.dateBasis
    );
  }, [invoices, filter, activeFiltersMap, search, activeFilters.dateBasis, filtered.length, isImportRunning]);

  const handleApplySuggestion = (s: RemovalSuggestion) => {
    setIsFiltering(true);
    if (s.kind === 'search') {
      setSearch('');
    } else if (s.kind === 'filter' && s.field) {
      setActiveFilters((prev) => removeFieldFromFilterState(prev, s.field!));
    }

    setTimeout(() => {
      setIsFiltering(false);
      const firstRow = document.querySelector('.list .row') as HTMLElement | null;
      if (firstRow) {
        firstRow.focus();
      } else {
        const filterBtn = document.querySelector('.inbox-filter-btn') as HTMLElement | null;
        filterBtn?.focus();
      }
    }, 180);
  };

  useEffect(() => {
    if (!targetDocToShow) return;
    const inv = targetDocToShow;
    const invId = inv.id;
    const invVendor = inv.invoice?.vendor_name || '';
    const invNum = inv.invoice?.invoice_number || '';
    const invCurr = (inv.invoice?.currency || 'INR').toUpperCase();
    const invTotal = inv.invoice?.total ?? 0;
    const invDate = inv.invoice?.invoice_date;

    if (search.trim()) {
      const q = search.trim().toLowerCase();
      if (
        !invVendor.toLowerCase().includes(q) &&
        !invNum.toLowerCase().includes(q) &&
        !invId.toLowerCase().includes(q)
      ) {
        setSearch('');
      }
    }

    setActiveFilters((prev) => {
      const next = { ...prev };
      if (next.vendors.length > 0 && !next.vendors.includes(invVendor)) {
        next.vendors = [];
      }
      if (next.currency !== 'ALL' && next.currency.toUpperCase() !== invCurr) {
        next.currency = 'ALL';
      }
      if (next.minAmount.trim() !== '' && invTotal < parseFloat(next.minAmount)) {
        next.minAmount = '';
      }
      if (next.maxAmount.trim() !== '' && invTotal > parseFloat(next.maxAmount)) {
        next.maxAmount = '';
      }
      if (next.datePreset !== 'all') {
        const range = getDateRangeForPreset(next.datePreset);
        if (range && invDate) {
          const iso = invDate.slice(0, 10);
          if ((range.start && iso < range.start) || (range.end && iso > range.end)) {
            next.datePreset = 'all';
          }
        }
      }
      return next;
    });

    onTargetDocHandled?.();

    setTimeout(() => {
      const targetRow = document.querySelector(`.list .row[data-id="${invId}"]`) as HTMLElement | null;
      targetRow?.scrollIntoView({ block: 'nearest' });
      targetRow?.focus();
    }, 100);
  }, [targetDocToShow, onTargetDocHandled, search]);

  const sorted = useMemo(() => {
    const comparator = (a: InvoiceSummaryItem, b: InvoiceSummaryItem) => {
      if (effectiveSort === 'CONFIDENCE_ASC') {
        const lowA = a.low_confidence_count ?? 0;
        const lowB = b.low_confidence_count ?? 0;
        if (lowA !== lowB) return lowB - lowA;

        const issA = a.issues_count ?? 0;
        const issB = b.issues_count ?? 0;
        if (issA !== issB) return issB - issA;

        const medA = a.medium_confidence_count ?? 0;
        const medB = b.medium_confidence_count ?? 0;
        if (medA !== medB) return medB - medA;

        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;

        return a.id.localeCompare(b.id);
      }
      if (effectiveSort === 'IMPORTED_DESC') {
        const timeA = a.imported_at ? Date.parse(a.imported_at) : 0;
        const timeB = b.imported_at ? Date.parse(b.imported_at) : 0;
        if (timeA !== timeB) return timeB - timeA;

        const invDateA = parseInvoiceTimestamp(a.invoice_date);
        const invDateB = parseInvoiceTimestamp(b.invoice_date);
        if (invDateA !== invDateB) return invDateB - invDateA;

        return a.id.localeCompare(b.id);
      }
      if (effectiveSort === 'DATE_DESC') {
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;
        const vDiff = (a.vendor_name || '').localeCompare(b.vendor_name || '');
        if (vDiff !== 0) return vDiff;
        return a.id.localeCompare(b.id);
      }
      if (effectiveSort === 'DATE_ASC') {
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA === 0 && timeB !== 0) return 1;
        if (timeB === 0 && timeA !== 0) return -1;
        if (timeA !== timeB) return timeA - timeB;
        const vDiff = (a.vendor_name || '').localeCompare(b.vendor_name || '');
        if (vDiff !== 0) return vDiff;
        return a.id.localeCompare(b.id);
      }
      if (effectiveSort === 'AMOUNT_DESC') {
        const currDiff = compareCurrencies(a.currency, b.currency);
        if (currDiff !== 0) return currDiff;
        const amtA = a.total ?? 0;
        const amtB = b.total ?? 0;
        if (amtA !== amtB) return amtB - amtA;
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;
        return a.id.localeCompare(b.id);
      }
      if (effectiveSort === 'AMOUNT_ASC') {
        const currDiff = compareCurrencies(a.currency, b.currency);
        if (currDiff !== 0) return currDiff;
        const amtA = a.total ?? 0;
        const amtB = b.total ?? 0;
        if (amtA !== amtB) return amtA - amtB;
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;
        return a.id.localeCompare(b.id);
      }
      if (effectiveSort === 'VENDOR_ASC') {
        const vA = (a.vendor_name || '').toLowerCase();
        const vB = (b.vendor_name || '').toLowerCase();
        const vDiff = vA.localeCompare(vB);
        if (vDiff !== 0) return vDiff;
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;
        return a.id.localeCompare(b.id);
      }
      return a.id.localeCompare(b.id);
    };

    const userChangedSort = prevSortDuringImportRef.current !== userSortBy;
    prevSortDuringImportRef.current = userSortBy;

    if (!isImportRunning || userChangedSort) {
      const nextSorted = [...filtered].sort(comparator);
      if (isImportRunning) {
        frozenOrderRef.current = new Map(nextSorted.map((item, idx) => [item.id, idx]));
      } else {
        frozenOrderRef.current = null;
      }
      return nextSorted;
    }

    if (!frozenOrderRef.current) {
      const initialSorted = [...filtered].sort(comparator);
      frozenOrderRef.current = new Map(initialSorted.map((item, idx) => [item.id, idx]));
      return initialSorted;
    }

    const orderMap = frozenOrderRef.current;
    const existing: InvoiceSummaryItem[] = [];
    const newlyArrived: InvoiceSummaryItem[] = [];
    for (const item of filtered) {
      if (orderMap.has(item.id)) {
        existing.push(item);
      } else {
        newlyArrived.push(item);
      }
    }
    existing.sort((a, b) => (orderMap.get(a.id) ?? 0) - (orderMap.get(b.id) ?? 0));
    return [...newlyArrived, ...existing];
  }, [filtered, effectiveSort, isImportRunning, userSortBy]);

  useEffect(() => {
    if (onVisibleIdsChange) {
      onVisibleIdsChange(sorted.map((item) => item.id));
    }
  }, [sorted, onVisibleIdsChange]);

  // Group by month ONLY when sorted by date (newest or oldest)
  const monthGroups = useMemo(() => {
    if (isImportRunning || (effectiveSort !== 'DATE_DESC' && effectiveSort !== 'DATE_ASC')) {
      return null;
    }
    const groups: { header: string; items: InvoiceSummaryItem[] }[] = [];
    let currentHeader = '';
    let currentItems: InvoiceSummaryItem[] = [];

    for (const item of sorted) {
      const header = getMonthGroupHeader(item.invoice_date);
      if (header !== currentHeader) {
        if (currentItems.length > 0) {
          groups.push({ header: currentHeader, items: currentItems });
        }
        currentHeader = header;
        currentItems = [item];
      } else {
        currentItems.push(item);
      }
    }
    if (currentItems.length > 0) {
      groups.push({ header: currentHeader, items: currentItems });
    }
    return groups;
  }, [sorted, effectiveSort]);

  const needsReviewCount = invoices.filter((i) => i.needs_review && !i.rejected).length;
  const approvedCount = invoices.filter((i) => !i.needs_review && !i.rejected).length;
  const rejectedCount = invoices.filter((i) => i.rejected).length;

  return (
    <section
      id="left-queue-panel"
      className="inbox"
      aria-label="Invoice Queue"
    >
      <header className="inbox-head">
        {/* Clean Queue Header */}
        <div className="inbox-title">
          <div className="inbox-title-left">
            <h2>Invoices</h2>
            <span className="inbox-count-badge">{invoices.length}</span>
          </div>

          <div className="inbox-title-right">
            {needsReviewCount > 0 && (
              <span className="badge warn plain">{needsReviewCount} review needed</span>
            )}
            {onToggleCollapse && (
              <button
                type="button"
                className="icon-btn panel-collapse-btn"
                onClick={onToggleCollapse}
                aria-expanded={!isCollapsed}
                aria-controls="left-queue-panel"
                aria-label="Collapse invoice list"
                title="Collapse invoice list (Ctrl/Cmd+B)"
              >
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <path d="M10 3.5L5.5 8l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            )}
          </div>
        </div>

        {/* Search */}
        <div className="search" role="search">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          <input
            ref={searchInputRef}
            id="search-input"
            type="search"
            placeholder="Search invoices"
            autoComplete="off"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onFocus={() => setIsSearchFocused(true)}
            onBlur={() => setIsSearchFocused(false)}
            onKeyDown={handleSearchKeyDown}
            aria-label="Search by vendor, invoice number, GSTIN, amount or date"
          />
          {search ? (
            <button
              type="button"
              className="search-clear-btn"
              onClick={() => {
                setSearch('');
                searchInputRef.current?.focus();
              }}
              aria-label="Clear search"
              title="Clear search"
            >
              <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                <path d="M4 4l8 8M12 4l-8 8" />
              </svg>
            </button>
          ) : !isSearchFocused ? (
            <kbd aria-hidden="true">/</kbd>
          ) : null}
        </div>

        {/* Active Filter Chips */}
        {chipItems.length > 0 && (
          <div className="filter-chips-row" aria-label="Active filters">
            {chipItems.map((chip) => (
              <FilterChip
                key={chip.fieldKey}
                data={chip}
                onRemove={handleChipRemove}
                onClickField={handleChipClick}
              />
            ))}
            {chipItems.length >= 2 && (
              <>
                <div className="filter-chips-divider" aria-hidden="true" />
                <button
                  type="button"
                  className="filter-chips-clear"
                  onClick={handleClearAllFilters}
                  aria-label="Clear all active filters"
                >
                  Clear
                </button>
              </>
            )}
          </div>
        )}

        {/* Balanced Segmented Tabs */}
        <div className="seg" role="tablist" aria-label="Filter invoices by status">
          <button
            role="tab"
            aria-selected={filter === 'NEEDS_REVIEW'}
            onClick={() => onFilterChange('NEEDS_REVIEW')}
          >
            Review <span>{needsReviewCount}</span>
          </button>
          <button
            role="tab"
            aria-selected={filter === 'APPROVED'}
            onClick={() => onFilterChange('APPROVED')}
          >
            Passed <span>{approvedCount}</span>
          </button>
          <button
            role="tab"
            aria-selected={filter === 'REJECTED'}
            onClick={() => onFilterChange('REJECTED')}
          >
            Rejected <span>{rejectedCount}</span>
          </button>
          <button
            role="tab"
            aria-selected={filter === 'ALL'}
            onClick={() => onFilterChange('ALL')}
          >
            All <span>{invoices.length}</span>
          </button>
        </div>
      </header>

      {/* Queue Filter & Sort Sub-bar */}
      <div className="inbox-subbar" aria-label="Queue sorting controls">
        <span className="inbox-subbar-count" aria-live="polite">
          {isFiltering ? (
            <span className="filtering-badge-indicator">
              <span className="pulse-mini" /> Updating...
            </span>
          ) : activeFilterCount > 0 || search.trim() ? (
            `${sorted.length} ${sorted.length === 1 ? 'document' : 'documents'} in current filters`
          ) : null}
        </span>
        <div className="inbox-sort-wrap">
          <label htmlFor="inbox-sort-select" className="inbox-sort-label">Sort:</label>
          <select
            id="inbox-sort-select"
            className="inbox-sort-select"
            value={effectiveSort}
            onChange={(e) => {
              const val = e.target.value as SortOption;
              setUserSortBy(val);
            }}
            aria-label="Sort queue by"
          >
            <option value="CONFIDENCE_ASC">Lowest Confidence</option>
            <option value="IMPORTED_DESC">Recently Imported</option>
            <option value="DATE_DESC">Date (Newest)</option>
            <option value="DATE_ASC">Date (Oldest)</option>
            <option value="AMOUNT_DESC">Amount (High to Low)</option>
            <option value="AMOUNT_ASC">Amount (Low to High)</option>
            <option value="VENDOR_ASC">Vendor (A → Z)</option>
          </select>
          <button
            type="button"
            className={`inbox-filter-btn ${activeFilterCount > 0 ? 'active' : ''}`}
            onClick={() => setIsFilterOpen((prev) => !prev)}
            aria-expanded={isFilterOpen}
            aria-label="Filter documents"
          >
            <svg
              width="12"
              height="12"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <polygon points="2 3 14 3 9.5 8.5 9.5 13 6.5 14.5 6.5 8.5 2 3" />
            </svg>
            <span>Filter</span>
            {activeFilterCount > 0 && <span className="filter-badge">{activeFilterCount}</span>}
          </button>
        </div>
        {isFiltering && <div className="filter-progress-bar" aria-hidden="true" />}
        <FilterPopover
          isOpen={isFilterOpen}
          onClose={() => {
            setIsFilterOpen(false);
            setFocusField(null);
          }}
          filters={activeFilters}
          onApply={handleApplyFilters}
          onClear={handleClearAllFilters}
          availableVendors={availableVendors}
          availableCurrencies={availableCurrencies}
          focusField={focusField}
        />
      </div>

      {/* Documents List */}
      <ul
        className={`list ${isFiltering ? 'filtering-transition' : ''}`}
        id="list"
        role="listbox"
        aria-label="Document list"
      >
        {/* Durable Server Jobs (queued/running/failed) */}
        {jobs
          .filter((j) => j.status === 'queued' || j.status === 'running')
          .map((j) => (
            <li key={`job-${j.id}`} className="row row-uploading" aria-disabled="true">
              <span className="row-dot pulsing" aria-hidden="true" />
              <span className="row-vendor" title={j.invoice_id}>
                {j.invoice_id}
              </span>
              <span className="row-amt">Auditing...</span>
              <span className="row-ref">{j.status === 'running' ? 'Processing' : 'Queued'}</span>
              <span className="row-date">Just now</span>
            </li>
          ))}

        {jobs
          .filter((j) => j.status === 'failed')
          .map((j) => (
            <li key={`job-fail-${j.id}`} className="row row-upload-failed">
              <span className="row-dot err" aria-hidden="true" />
              <span className="row-vendor" title={j.invoice_id}>
                {j.invoice_id}
              </span>
              <span className="row-amt" style={{ color: 'var(--err-fg)' }}>Failed</span>
              <span className="row-ref" title={j.last_error || undefined}>
                {j.last_error || 'Extraction failed'}
              </span>
              {onRetryJob && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => onRetryJob(j.id)}
                >
                  Retry
                </button>
              )}
            </li>
          ))}

        {/* Pinned Processing Strip (max 2 active rows + N waiting + failed rows) */}
        {bulkState.activeFiles.slice(0, 2).map((item) => (
          <li key={item.id} className="row row-uploading" aria-disabled="true">
            <span className="row-dot pulsing" aria-hidden="true" />
            <span className="row-vendor" title={item.fileName}>
              {item.fileName}
            </span>
            <span className="row-amt">Auditing...</span>
            <span className="row-ref">
              {item.status === 'waiting-to-retry' ? 'Waiting to retry...' : 'Processing'}
            </span>
            <span className="row-date">Just now</span>
          </li>
        ))}
        {bulkState.waitingCount > 0 && (
          <li className="queue-waiting-line" aria-hidden="true">
            <span className="num">{bulkState.waitingCount}</span> waiting
          </li>
        )}
        {bulkState.items
          .filter((item) => item.status === 'failed')
          .map((item) => (
            <li key={item.id} className="row row-upload-failed">
              <span className="row-dot rejected" title="Import failed" aria-label="Import failed" />
              <span className="row-vendor" title={item.fileName}>
                {item.fileName}
              </span>
              <span className="row-amt" style={{ color: 'var(--err-fg)' }}>Failed</span>
              <span className="row-ref" title={item.reason || 'Could not read this file'}>
                {item.reason || 'Could not read this file'}
              </span>
              <span className="row-date">Just now</span>
            </li>
          ))}

        {isLoading && invoices.length === 0 ? (
          <li className="empty">
            <strong>Loading documents...</strong>
            Fetching records from pipeline.
          </li>
        ) : invoices.length === 0 && bulkState.activeFiles.length === 0 && bulkState.failed === 0 ? (
          <li className="empty" aria-live="polite">
            Imported invoices will show up here.
          </li>
        ) : sorted.length === 0 && bulkState.activeFiles.length === 0 && bulkState.failed === 0 ? (
          <li className="empty-state-card" aria-live="polite">
            <h3 className="empty-state-title">No invoices match</h3>
            {removalSuggestions.length === 1 ? (
              <>
                <p className="empty-state-desc">
                  {removalSuggestions[0].label} is hiding everything else.
                </p>
                <div className="empty-state-actions">
                  <button
                    type="button"
                    className="empty-suggestion-btn"
                    onClick={() => handleApplySuggestion(removalSuggestions[0])}
                  >
                    Remove {removalSuggestions[0].valueLabel} to see {removalSuggestions[0].resultCount}
                  </button>
                </div>
              </>
            ) : removalSuggestions.length > 1 ? (
              <>
                <p className="empty-state-desc">These filters are hiding results:</p>
                <div className="empty-state-actions">
                  {removalSuggestions.map((s) => (
                    <button
                      key={s.label}
                      type="button"
                      className="empty-suggestion-btn"
                      onClick={() => handleApplySuggestion(s)}
                    >
                      Remove {s.label} to see {s.resultCount}
                    </button>
                  ))}
                </div>
              </>
            ) : activeFilterCount > 0 || search.trim() ? (
              <>
                <p className="empty-state-desc">Nothing matches this combination.</p>
                <div className="empty-state-actions">
                  <button
                    type="button"
                    className="empty-clear-all-btn"
                    onClick={handleClearAllFilters}
                  >
                    Clear all filters
                  </button>
                </div>
              </>
            ) : (
              <p className="empty-state-desc">No invoices found in this view.</p>
            )}
          </li>
        ) : monthGroups ? (
          monthGroups.map((group) => (
            <React.Fragment key={group.header}>
              <li className="list-group-header" aria-hidden="true">
                <span>{group.header}</span>
                <span className="list-group-count">({group.items.length})</span>
              </li>
              {group.items.map((inv) => {
                const isSelected = inv.id === selectedId;
                const matchResult = search.trim()
                  ? matchesInvoice(inv, filter, activeFiltersMap, search, activeFilters.dateBasis)
                  : null;
                const isVendorMatch = matchResult?.matched && matchResult.field === 'vendor_name';
                const isInvoiceNumMatch = matchResult?.matched && matchResult.field === 'invoice_number';
                const showUnderlineMatch =
                  matchResult?.matched &&
                  matchResult.field &&
                  matchResult.field !== 'vendor_name' &&
                  matchResult.field !== 'invoice_number' &&
                  matchResult.field !== 'id';

                return (
                  <li
                    key={inv.id}
                    data-id={inv.id}
                    className={`row ${showUnderlineMatch ? 'has-match-feedback' : ''} ${recentlyFinishedIds.has(inv.id) ? 'row-just-finished' : ''}`}
                    role="option"
                    tabIndex={0}
                    aria-selected={isSelected}
                    onClick={() => onSelect(inv.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelect(inv.id);
                      }
                    }}
                  >
                    {inv.rejected ? (
                      <span
                        className="row-dot rejected"
                        title="Rejected invoice"
                        aria-label="Rejected invoice"
                      />
                    ) : inv.needs_review ? (
                      <span
                        className="row-dot"
                        title="Needs review"
                        aria-label="Needs review"
                      />
                    ) : (
                      <span className="row-dot-placeholder" aria-hidden="true" />
                    )}
                    <span className="row-vendor" title={inv.vendor_name}>
                      {isVendorMatch
                        ? renderHighlightedText(inv.vendor_name || 'Unknown Vendor', search)
                        : (inv.vendor_name || 'Unknown Vendor')}
                    </span>
                    <span className="row-amt">{formatMoney(inv.total, inv.currency)}</span>
                    <span className="row-ref">
                      #
                      {isInvoiceNumMatch
                        ? renderHighlightedText(inv.invoice_number || 'UNKNOWN', search)
                        : (inv.invoice_number || 'UNKNOWN')}
                      {inv.rejected ? (
                        <span className="row-rejected-tag"> · Rejected</span>
                      ) : inv.is_duplicate ? (
                        <span className="row-dup-tag"> · Duplicate</span>
                      ) : null}
                      {inv.gl_category && inv.gl_category !== 'Other' ? (
                        <span className="row-gl-tag"> · {inv.gl_category}</span>
                      ) : null}
                      {!inv.rejected && inv.low_confidence_count && inv.low_confidence_count > 0 ? (
                        <span className="row-uncertain-pill" title={`${inv.low_confidence_count} low-confidence field(s)`}>
                          <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                            <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                            <path d="M8 6.5v3" strokeLinecap="round" />
                            <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                          </svg>
                          <span>{inv.low_confidence_count} uncertain</span>
                        </span>
                      ) : null}
                    </span>
                    <span className="row-date">{formatDisplayDate(inv.invoice_date)}</span>
                    {showUnderlineMatch && (
                      <div className="row-match-line">
                        <span className="row-match-label">
                          <svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                            <circle cx="7" cy="7" r="4.5" />
                            <path d="M10.5 10.5L14 14" strokeLinecap="round" />
                          </svg>
                          {matchResult?.matchedLabel} ·
                        </span>
                        <span className="row-match-val">
                          {renderHighlightedText(matchResult?.matchedValue || '', search)}
                        </span>
                      </div>
                    )}
                  </li>
                );
              })}
            </React.Fragment>
          ))
        ) : (
          sorted.map((inv) => {
            const isSelected = inv.id === selectedId;
            const matchResult = search.trim()
              ? matchesInvoice(inv, filter, activeFiltersMap, search, activeFilters.dateBasis)
              : null;
            const isVendorMatch = matchResult?.matched && matchResult.field === 'vendor_name';
            const isInvoiceNumMatch = matchResult?.matched && matchResult.field === 'invoice_number';
            const showUnderlineMatch =
              matchResult?.matched &&
              matchResult.field &&
              matchResult.field !== 'vendor_name' &&
              matchResult.field !== 'invoice_number' &&
              matchResult.field !== 'id';

            return (
              <li
                key={inv.id}
                data-id={inv.id}
                className={`row ${showUnderlineMatch ? 'has-match-feedback' : ''} ${recentlyFinishedIds.has(inv.id) ? 'row-just-finished' : ''}`}
                role="option"
                tabIndex={0}
                aria-selected={isSelected}
                onClick={() => onSelect(inv.id)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelect(inv.id);
                  }
                }}
              >
                {inv.rejected ? (
                  <span
                    className="row-dot rejected"
                    title="Rejected invoice"
                    aria-label="Rejected invoice"
                  />
                ) : inv.needs_review ? (
                  <span
                    className="row-dot"
                    title="Needs review"
                    aria-label="Needs review"
                  />
                ) : (
                  <span className="row-dot-placeholder" aria-hidden="true" />
                )}
                <span className="row-vendor" title={inv.vendor_name}>
                  {isVendorMatch
                    ? renderHighlightedText(inv.vendor_name || 'Unknown Vendor', search)
                    : (inv.vendor_name || 'Unknown Vendor')}
                </span>
                <span className="row-amt">{formatMoney(inv.total, inv.currency)}</span>
                <span className="row-ref">
                  #
                  {isInvoiceNumMatch
                    ? renderHighlightedText(inv.invoice_number || 'UNKNOWN', search)
                    : (inv.invoice_number || 'UNKNOWN')}
                  {inv.rejected ? (
                    <span className="row-rejected-tag"> · Rejected</span>
                  ) : inv.is_duplicate ? (
                    <span className="row-dup-tag"> · Duplicate</span>
                  ) : null}
                  {inv.gl_category && inv.gl_category !== 'Other' ? (
                    <span className="row-gl-tag"> · {inv.gl_category}</span>
                  ) : null}
                  {!inv.rejected && inv.low_confidence_count && inv.low_confidence_count > 0 ? (
                    <span className="row-uncertain-pill" title={`${inv.low_confidence_count} low-confidence field(s)`}>
                      <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                        <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                        <path d="M8 6.5v3" strokeLinecap="round" />
                        <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                      </svg>
                      <span>{inv.low_confidence_count} uncertain</span>
                    </span>
                  ) : null}
                </span>
                <span className="row-date">{formatDisplayDate(inv.invoice_date)}</span>
                {showUnderlineMatch && (
                  <div className="row-match-line">
                    <span className="row-match-label">
                      <svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                        <circle cx="7" cy="7" r="4.5" />
                        <path d="M10.5 10.5L14 14" strokeLinecap="round" />
                      </svg>
                      {matchResult?.matchedLabel} ·
                    </span>
                    <span className="row-match-val">
                      {renderHighlightedText(matchResult?.matchedValue || '', search)}
                    </span>
                  </div>
                )}
              </li>
            );
          })
        )}
      </ul>
    </section>
  );
};
