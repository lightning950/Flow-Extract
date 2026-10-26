import React, { useState } from 'react';
import type { InvoiceSummaryItem } from '../types';
import { getInitials, getHue, formatMoney } from '../utils/format';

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
  const [isDragOver, setIsDragOver] = useState(false);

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

      {/* Uploading Status Banner */}
      {isUploading && (
        <div className="upload-banner">
          <span className="spinner-sm" aria-hidden="true" />
          <div className="upload-banner-info">
            <strong>Extracting {uploadFileName}...</strong>
            <span>Gemini multimodal OCR & compliance audit</span>
          </div>
        </div>
      )}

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

      {/* Documents List */}
      <ul className="list" id="list" role="listbox" aria-label="Document list">
        {isLoading && invoices.length === 0 ? (
          <li className="empty">
            <strong>Loading documents...</strong>
            Fetching records from pipeline.
          </li>
        ) : filtered.length === 0 ? (
          <li className="empty">
            <strong>No matching invoices</strong>
            Try searching for a different vendor or reference number.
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
