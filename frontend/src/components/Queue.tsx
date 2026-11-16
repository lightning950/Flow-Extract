import React, { useState, useMemo } from 'react';
import type { InvoiceSummaryItem, FilterState } from '../types';
import { DEFAULT_FILTER_STATE } from '../types';
import { formatMoney, parseInvoiceTimestamp, formatDisplayDate } from '../utils/format';
import { FilterPopover, getActiveFilterCount, getDateRangeForPreset } from './FilterPopover';

export type SortOption =
  | 'DATE_DESC'
  | 'DATE_ASC'
  | 'AMOUNT_DESC'
  | 'AMOUNT_ASC'
  | 'VENDOR_ASC';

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
  onDropFile?: (file: File) => void;
  isUploading?: boolean;
  uploadFileName?: string;
  uploadError?: string | null;
  onDismissError?: () => void;
}

export const Queue: React.FC<QueueProps> = ({
  invoices,
  selectedId,
  onSelect,
  isLoading,
  filter,
  onFilterChange,
  onDropFile,
  isUploading,
  uploadFileName,
  uploadError,
  onDismissError,
}) => {
  const [search, setSearch] = useState('');
  const [sortBy, setSortBy] = useState<SortOption>('DATE_DESC');
  const [isDragOver, setIsDragOver] = useState(false);
  const [activeFilters, setActiveFilters] = useState<FilterState>(DEFAULT_FILTER_STATE);
  const [isFilterOpen, setIsFilterOpen] = useState(false);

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

  const activeFilterCount = useMemo(() => {
    return getActiveFilterCount(activeFilters);
  }, [activeFilters]);

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node)) {
      setIsDragOver(false);
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (file && onDropFile) {
      onDropFile(file);
    }
  };

  const filtered = useMemo(() => {
    return invoices.filter((item) => {
      // 1. Status Tab filter
      if (filter === 'NEEDS_REVIEW' && (item.rejected || !item.needs_review)) return false;
      if (filter === 'APPROVED' && (item.rejected || item.needs_review)) return false;
      if (filter === 'REJECTED' && !item.rejected) return false;

      // 2. Search query filter
      if (search.trim()) {
        const q = search.toLowerCase();
        const vMatch = (item.vendor_name || '').toLowerCase().includes(q);
        const nMatch = (item.invoice_number || '').toLowerCase().includes(q);
        const idMatch = item.id.toLowerCase().includes(q);
        if (!vMatch && !nMatch && !idMatch) return false;
      }

      // 3. Date range filter
      let rangeStart = '';
      let rangeEnd = '';
      if (activeFilters.datePreset === 'custom') {
        rangeStart = activeFilters.customStartDate;
        rangeEnd = activeFilters.customEndDate;
      } else if (activeFilters.datePreset !== 'all') {
        const range = getDateRangeForPreset(activeFilters.datePreset);
        if (range) {
          rangeStart = range.start;
          rangeEnd = range.end;
        }
      }

      if (rangeStart || rangeEnd) {
        const rawDate = activeFilters.dateBasis === 'imported_at' ? item.imported_at : item.invoice_date;
        if (!rawDate) return false;
        const dateIso = rawDate.slice(0, 10);
        if (rangeStart && dateIso < rangeStart) return false;
        if (rangeEnd && dateIso > rangeEnd) return false;
      }

      // 4. Vendor filter
      if (activeFilters.vendors.length > 0) {
        if (!item.vendor_name || !activeFilters.vendors.includes(item.vendor_name)) {
          return false;
        }
      }

      // 5. Currency filter
      if (activeFilters.currency !== 'ALL') {
        const itemCurr = (item.currency || 'INR').toUpperCase();
        if (itemCurr !== activeFilters.currency.toUpperCase()) {
          return false;
        }
      }

      // 6. Amount range filter
      if (activeFilters.minAmount.trim() !== '') {
        const min = parseFloat(activeFilters.minAmount);
        if (!isNaN(min) && (item.total ?? 0) < min) {
          return false;
        }
      }
      if (activeFilters.maxAmount.trim() !== '') {
        const max = parseFloat(activeFilters.maxAmount);
        if (!isNaN(max) && (item.total ?? 0) > max) {
          return false;
        }
      }

      return true;
    });
  }, [invoices, filter, search, activeFilters]);

  const sorted = useMemo(() => {
    return [...filtered].sort((a, b) => {
      if (sortBy === 'DATE_DESC') {
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;
        return (a.vendor_name || '').localeCompare(b.vendor_name || '');
      }
      if (sortBy === 'DATE_ASC') {
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA === 0 && timeB !== 0) return 1;
        if (timeB === 0 && timeA !== 0) return -1;
        if (timeA !== timeB) return timeA - timeB;
        return (a.vendor_name || '').localeCompare(b.vendor_name || '');
      }
      if (sortBy === 'AMOUNT_DESC') {
        const currDiff = compareCurrencies(a.currency, b.currency);
        if (currDiff !== 0) return currDiff;
        const amtA = a.total ?? 0;
        const amtB = b.total ?? 0;
        if (amtA !== amtB) return amtB - amtA;
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;
        return (a.vendor_name || '').localeCompare(b.vendor_name || '');
      }
      if (sortBy === 'AMOUNT_ASC') {
        const currDiff = compareCurrencies(a.currency, b.currency);
        if (currDiff !== 0) return currDiff;
        const amtA = a.total ?? 0;
        const amtB = b.total ?? 0;
        if (amtA !== amtB) return amtA - amtB;
        const timeA = parseInvoiceTimestamp(a.invoice_date);
        const timeB = parseInvoiceTimestamp(b.invoice_date);
        if (timeA !== timeB) return timeB - timeA;
        return (a.vendor_name || '').localeCompare(b.vendor_name || '');
      }
      if (sortBy === 'VENDOR_ASC') {
        const vA = (a.vendor_name || '').toLowerCase();
        const vB = (b.vendor_name || '').toLowerCase();
        return vA.localeCompare(vB);
      }
      return 0;
    });
  }, [filtered, sortBy]);

  const needsReviewCount = invoices.filter((i) => i.needs_review && !i.rejected).length;
  const approvedCount = invoices.filter((i) => !i.needs_review && !i.rejected).length;
  const rejectedCount = invoices.filter((i) => i.rejected).length;

  return (
    <section
      className={`inbox ${isDragOver ? 'drag-active' : ''}`}
      aria-label="Invoice Queue"
      onDragOver={handleDragOver}
      onDragLeave={handleDragLeave}
      onDrop={handleDrop}
    >
      <header className="inbox-head">
        {/* Clean Queue Header */}
        <div className="inbox-title">
          <div className="inbox-title-left">
            <h2>Invoices</h2>
            <span className="inbox-count-badge">{invoices.length}</span>
          </div>

          {needsReviewCount > 0 ? (
            <span className="badge warn plain">{needsReviewCount} review needed</span>
          ) : (
            <span className="badge ok plain">All passed</span>
          )}
        </div>

        {/* Search */}
        <label className="search" htmlFor="search-input">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          <input
            id="search-input"
            type="search"
            placeholder="Search vendor or invoice #"
            autoComplete="off"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search invoices"
          />
          <kbd>/</kbd>
        </label>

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

      {/* Upload Error Banner */}
      {uploadError && (
        <div className="upload-error-banner">
          <div className="upload-error-info">
            <strong>Import Failed</strong>
            <span>{uploadError}</span>
          </div>
          {onDismissError && (
            <button
              type="button"
              className="icon-btn-sm"
              onClick={onDismissError}
              aria-label="Dismiss error"
            >
              ✕
            </button>
          )}
        </div>
      )}

      {/* Drag Over Notice */}
      {isDragOver && (
        <div className="dropzone-notice">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
            <path d="M12 4v12m-4-4l4-4 4 4" strokeLinecap="round" strokeLinejoin="round" />
            <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" strokeLinecap="round" />
          </svg>
          <span>Drop file to import & extract</span>
        </div>
      )}

      {/* Queue Filter & Sort Sub-bar */}
      <div className="inbox-subbar" aria-label="Queue sorting controls">
        <span className="inbox-subbar-count">
          {sorted.length} {sorted.length === 1 ? 'document' : 'documents'}
        </span>
        <div className="inbox-sort-wrap">
          <label htmlFor="inbox-sort-select" className="inbox-sort-label">Sort:</label>
          <select
            id="inbox-sort-select"
            className="inbox-sort-select"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as SortOption)}
            aria-label="Sort queue by"
          >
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
        <FilterPopover
          isOpen={isFilterOpen}
          onClose={() => setIsFilterOpen(false)}
          filters={activeFilters}
          onApply={(next) => setActiveFilters(next)}
          onClear={() => setActiveFilters(DEFAULT_FILTER_STATE)}
          availableVendors={availableVendors}
          availableCurrencies={availableCurrencies}
        />
      </div>

      {/* Documents List */}
      <ul className="list" id="list" role="listbox" aria-label="Document list">
        {/* Real-time Optimistic Ingestion Row */}
        {isUploading && (
          <li className="row row-uploading" aria-disabled="true">
            <span className="row-dot pulsing" aria-hidden="true" />
            <span className="row-vendor" title={uploadFileName || 'Extracting document...'}>
              {uploadFileName || 'Extracting document...'}
            </span>
            <span className="row-amt">Auditing...</span>
            <span className="row-ref">Processing</span>
            <span className="row-date">Just now</span>
          </li>
        )}

        {isLoading && invoices.length === 0 ? (
          <li className="empty">
            <strong>Loading documents...</strong>
            Fetching records from pipeline.
          </li>
        ) : sorted.length === 0 && !isUploading ? (
          <li className="empty">
            <strong>No matching invoices</strong>
            {activeFilterCount > 0 || search.trim() ? (
              <>
                <span style={{ marginTop: '2px', color: 'var(--text-3)' }}>
                  No documents match active filters or search terms.
                </span>
                <button
                  type="button"
                  className="link-btn-clear"
                  onClick={() => {
                    setSearch('');
                    setActiveFilters(DEFAULT_FILTER_STATE);
                  }}
                >
                  Clear filters
                </button>
              </>
            ) : (
              <span>No invoices found in this view.</span>
            )}
          </li>
        ) : (
          sorted.map((inv) => {
            const isSelected = inv.id === selectedId;

            return (
              <li
                key={inv.id}
                className="row"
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
                  <span aria-hidden="true" />
                )}
                <span className="row-vendor" title={inv.vendor_name}>
                  {inv.vendor_name || 'Unknown Vendor'}
                </span>
                <span className="row-amt">{formatMoney(inv.total, inv.currency)}</span>
                <span className="row-ref">
                  #{inv.invoice_number || 'UNKNOWN'}
                  {inv.rejected ? (
                    <span className="row-rejected-tag"> · Rejected</span>
                  ) : inv.is_duplicate ? (
                    <span className="row-dup-tag"> · Duplicate</span>
                  ) : null}
                </span>
                <span className="row-date">{formatDisplayDate(inv.invoice_date)}</span>
              </li>
            );
          })
        )}
      </ul>
    </section>
  );
};
