import React, { useState } from 'react';
import type { InvoiceSummaryItem, KPIs } from '../types';
import { getInitials, getHue, formatMoney } from '../utils/format';

interface QueueProps {
  invoices: InvoiceSummaryItem[];
  kpis: KPIs | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
  isLoading: boolean;
  filter: string;
  onFilterChange: (f: string) => void;
}

export const Queue: React.FC<QueueProps> = ({
  invoices,
  kpis,
  selectedId,
  onSelect,
  isLoading,
  filter,
  onFilterChange,
}) => {
  const [search, setSearch] = useState('');

  const filtered = invoices.filter((item) => {
    if (filter === 'NEEDS_REVIEW' && !item.needs_review) return false;
    if (filter === 'APPROVED' && item.needs_review) return false;

    if (!search.trim()) return true;
    const q = search.toLowerCase();
    return (
      (item.vendor_name || '').toLowerCase().includes(q) ||
      (item.invoice_number || '').toLowerCase().includes(q) ||
      item.id.toLowerCase().includes(q)
    );
  });

  const needsReviewCount = invoices.filter((i) => i.needs_review).length;
  const approvedCount = invoices.filter((i) => !i.needs_review).length;
  const stpRate = kpis?.stp_rate ?? 95.8;

  return (
    <section className="inbox" aria-label="Inbox">
      <header className="inbox-head">
        <div className="inbox-title">
          <h1>Inbox</h1>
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
            placeholder="Search vendor or invoice"
            autoComplete="off"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search inbox"
          />
          <kbd>/</kbd>
        </label>

        {/* Segmented Control */}
        <div className="seg" role="tablist" aria-label="Filter by status">
          <button
            role="tab"
            aria-selected={filter === 'NEEDS_REVIEW'}
            onClick={() => onFilterChange('NEEDS_REVIEW')}
          >
            Needs review <span>{needsReviewCount}</span>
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
            aria-selected={filter === 'ALL'}
            onClick={() => onFilterChange('ALL')}
          >
            All <span>{invoices.length}</span>
          </button>
        </div>
      </header>

      {/* Stat Strip */}
      <div className="inbox-stat">
        <span>
          <b>{stpRate.toFixed(1)}%</b> processed without review
        </span>
      </div>

      {/* Rows */}
      <ul className="list" id="list" role="listbox" aria-label="Documents">
        {isLoading && invoices.length === 0 ? (
          <li className="empty">
            <strong>Loading documents...</strong>
            Fetching records from pipeline.
          </li>
        ) : filtered.length === 0 ? (
          <li className="empty">
            <strong>No matching documents</strong>
            Try searching for a different vendor or invoice number.
          </li>
        ) : (
          filtered.map((inv) => {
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
                <span
                  className="vendor-mark"
                  style={{ ['--h' as any]: getHue(inv.vendor_name) }}
                  aria-hidden="true"
                >
                  {getInitials(inv.vendor_name)}
                </span>
                <span className="row-vendor" title={inv.vendor_name}>
                  {inv.vendor_name || 'Unknown Vendor'}
                </span>
                <span className="row-amt">{formatMoney(inv.total, inv.currency)}</span>
                <span className="row-ref">#{inv.invoice_number || 'UNKNOWN'}</span>
                <span className="row-date">{inv.invoice_date || '—'}</span>
                <span className="row-meta">
                  {inv.needs_review ? (
                    <span className="badge warn">
                      {inv.issues_count > 1 ? `${inv.issues_count} actions needed` : 'Action required'}
                    </span>
                  ) : inv.human_reviewed ? (
                    <span className="badge ok">Approved</span>
                  ) : (
                    <span className="badge neutral">Passed checks</span>
                  )}
                </span>
              </li>
            );
          })
        )}
      </ul>
    </section>
  );
};
