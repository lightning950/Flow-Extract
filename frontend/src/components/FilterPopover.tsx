import React, { useState, useEffect, useRef, useMemo } from 'react';
import type { FilterState, DatePreset } from '../types';
import { DEFAULT_FILTER_STATE } from '../types';

interface FilterPopoverProps {
  isOpen: boolean;
  onClose: () => void;
  filters: FilterState;
  onApply: (nextFilters: FilterState) => void;
  onClear: () => void;
  availableVendors: string[];
  availableCurrencies: string[];
  focusField?: string | null;
}

export function getDateRangeForPreset(preset: DatePreset): { start: string; end: string } | null {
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

export function getActiveFilterCount(filters: FilterState): number {
  let count = 0;
  if (filters.datePreset !== 'all' || filters.customStartDate || filters.customEndDate) {
    count++;
  }
  if (filters.vendors.length > 0) {
    count++;
  }
  if (filters.currency !== 'ALL') {
    count++;
  }
  if (filters.minAmount.trim() !== '' || filters.maxAmount.trim() !== '') {
    count++;
  }
  return count;
}

export const FilterPopover: React.FC<FilterPopoverProps> = ({
  isOpen,
  onClose,
  filters,
  onApply,
  onClear,
  availableVendors,
  availableCurrencies,
  focusField,
}) => {
  const popoverRef = useRef<HTMLDivElement>(null);
  const vendorInputRef = useRef<HTMLInputElement>(null);
  const currencySelectRef = useRef<HTMLSelectElement>(null);
  const dateSelectRef = useRef<HTMLSelectElement>(null);
  const amountInputRef = useRef<HTMLInputElement>(null);

  const [draft, setDraft] = useState<FilterState>(filters);
  const [vendorSearch, setVendorSearch] = useState('');
  const [placement, setPlacement] = useState<'bottom' | 'top'>('bottom');
  const [maxHeightStyle, setMaxHeightStyle] = useState<number>(440);

  // Position and clamp height based on available viewport space
  useEffect(() => {
    if (!isOpen) return;

    const updatePosition = () => {
      if (!popoverRef.current) return;
      const parent = popoverRef.current.parentElement;
      if (!parent) return;

      const rect = parent.getBoundingClientRect();
      const viewportHeight = window.innerHeight;
      const spaceBelow = viewportHeight - rect.bottom - 16;
      const spaceAbove = rect.top - 16;

      if (spaceBelow < 280 && spaceAbove > spaceBelow) {
        setPlacement('top');
        setMaxHeightStyle(Math.max(200, Math.min(460, Math.floor(spaceAbove))));
      } else {
        setPlacement('bottom');
        setMaxHeightStyle(Math.max(200, Math.min(460, Math.floor(spaceBelow))));
      }
    };

    updatePosition();
    window.addEventListener('resize', updatePosition);
    return () => window.removeEventListener('resize', updatePosition);
  }, [isOpen]);

  // Sync draft state whenever popover opens
  useEffect(() => {
    if (isOpen) {
      setDraft(filters);
      setVendorSearch('');
      if (focusField) {
        setTimeout(() => {
          if (focusField === 'vendor') vendorInputRef.current?.focus();
          else if (focusField === 'currency') currencySelectRef.current?.focus();
          else if (focusField === 'date') dateSelectRef.current?.focus();
          else if (focusField === 'amount') amountInputRef.current?.focus();
        }, 60);
      }
    }
  }, [isOpen, filters, focusField]);

  // Handle outside click & Esc key
  useEffect(() => {
    if (!isOpen) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };

    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      if (popoverRef.current && !popoverRef.current.contains(target)) {
        // Ignore clicks on the trigger button itself (handled by its own onClick)
        if (target.closest('.inbox-filter-btn')) return;
        onClose();
      }
    };

    document.addEventListener('keydown', handleKeyDown);
    document.addEventListener('mousedown', handleClickOutside);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, [isOpen, onClose]);

  const filteredVendors = useMemo(() => {
    if (!vendorSearch.trim()) return availableVendors;
    const q = vendorSearch.toLowerCase();
    return availableVendors.filter((v) => v.toLowerCase().includes(q));
  }, [availableVendors, vendorSearch]);

  if (!isOpen) return null;

  const toggleVendor = (vendor: string) => {
    setDraft((prev) => {
      const exists = prev.vendors.includes(vendor);
      return {
        ...prev,
        vendors: exists ? prev.vendors.filter((v) => v !== vendor) : [...prev.vendors, vendor],
      };
    });
  };

  const handleApply = () => {
    onApply(draft);
    onClose();
  };

  const handleClear = () => {
    setDraft(DEFAULT_FILTER_STATE);
    onClear();
    onClose();
  };

  return (
    <div
      className={`filter-popover placement-${placement}`}
      ref={popoverRef}
      style={{ maxHeight: `${maxHeightStyle}px` }}
      role="dialog"
      aria-label="Filter invoices"
      aria-modal="true"
    >
      <div className="filter-popover-header">
        <span className="filter-popover-title">Filter Queue</span>
        <button
          type="button"
          className="icon-btn-sm"
          onClick={onClose}
          aria-label="Close filter popover"
        >
          ✕
        </button>
      </div>

      <div className="filter-popover-body">
        {/* Date Basis Toggle */}
        <div className="filter-group">
          <label className="filter-group-label">Date Basis</label>
          <div className="filter-toggle-row">
            <button
              type="button"
              className={`filter-toggle-btn ${draft.dateBasis === 'invoice_date' ? 'active' : ''}`}
              onClick={() => setDraft((p) => ({ ...p, dateBasis: 'invoice_date' }))}
            >
              Invoice date
            </button>
            <button
              type="button"
              className={`filter-toggle-btn ${draft.dateBasis === 'imported_at' ? 'active' : ''}`}
              onClick={() => setDraft((p) => ({ ...p, dateBasis: 'imported_at' }))}
            >
              Date imported
            </button>
          </div>
        </div>

        {/* Date Range Preset */}
        <div className="filter-group">
          <label className="filter-group-label">Date Range</label>
          <select
            ref={dateSelectRef}
            className="filter-select"
            value={draft.datePreset}
            onChange={(e) => setDraft((p) => ({ ...p, datePreset: e.target.value as DatePreset }))}
          >
            <option value="all">All time</option>
            <option value="this_month">This month</option>
            <option value="last_month">Last month</option>
            <option value="last_3_months">Last 3 months</option>
            <option value="custom">Custom range</option>
          </select>

          {draft.datePreset === 'custom' && (
            <div className="filter-inputs-row" style={{ marginTop: '4px' }}>
              <input
                type="date"
                className="filter-input"
                value={draft.customStartDate}
                onChange={(e) => setDraft((p) => ({ ...p, customStartDate: e.target.value }))}
                aria-label="Start date"
              />
              <span style={{ fontSize: '11px', color: 'var(--text-3)' }}>to</span>
              <input
                type="date"
                className="filter-input"
                value={draft.customEndDate}
                onChange={(e) => setDraft((p) => ({ ...p, customEndDate: e.target.value }))}
                aria-label="End date"
              />
            </div>
          )}
        </div>

        {/* Vendor Searchable Multi-Select */}
        <div className="filter-group">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
            <label className="filter-group-label">Vendor</label>
            {draft.vendors.length > 0 && (
              <span style={{ fontSize: '10px', color: 'var(--text-3)' }}>
                {draft.vendors.length} selected
              </span>
            )}
          </div>
          <input
            ref={vendorInputRef}
            type="search"
            className="filter-input filter-vendor-search"
            placeholder="Search vendors..."
            value={vendorSearch}
            onChange={(e) => setVendorSearch(e.target.value)}
          />
          <div className="filter-vendor-list">
            {filteredVendors.length === 0 ? (
              <div style={{ padding: '6px', fontSize: '11px', color: 'var(--text-3)' }}>
                No vendors found
              </div>
            ) : (
              filteredVendors.map((vendor) => {
                const checked = draft.vendors.includes(vendor);
                return (
                  <label key={vendor} className="filter-vendor-item">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleVendor(vendor)}
                    />
                    <span
                      style={{
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                      title={vendor}
                    >
                      {vendor}
                    </span>
                  </label>
                );
              })
            )}
          </div>
        </div>

        {/* Currency Selector */}
        <div className="filter-group">
          <label className="filter-group-label">Currency</label>
          <select
            ref={currencySelectRef}
            className="filter-select"
            value={draft.currency}
            onChange={(e) => setDraft((p) => ({ ...p, currency: e.target.value }))}
          >
            <option value="ALL">All Currencies</option>
            {availableCurrencies.map((c) => (
              <option key={c} value={c}>
                {c === 'INR' ? 'INR (₹)' : c === 'USD' ? 'USD ($)' : c}
              </option>
            ))}
          </select>
        </div>

        {/* Amount Range */}
        <div className="filter-group">
          <label className="filter-group-label">Amount Range</label>
          <div className="filter-inputs-row">
            <input
              ref={amountInputRef}
              type="number"
              className="filter-input"
              placeholder="Min"
              min="0"
              step="any"
              value={draft.minAmount}
              onChange={(e) => setDraft((p) => ({ ...p, minAmount: e.target.value }))}
            />
            <span style={{ fontSize: '11px', color: 'var(--text-3)' }}>—</span>
            <input
              type="number"
              className="filter-input"
              placeholder="Max"
              min="0"
              step="any"
              value={draft.maxAmount}
              onChange={(e) => setDraft((p) => ({ ...p, maxAmount: e.target.value }))}
            />
          </div>
        </div>
      </div>

      <div className="filter-popover-footer">
        <button type="button" className="filter-clear-btn" onClick={handleClear}>
          Clear all
        </button>
        <button type="button" className="filter-apply-btn" onClick={handleApply}>
          Apply changes
        </button>
      </div>
    </div>
  );
};
