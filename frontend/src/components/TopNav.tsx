import React, { useRef, useState, useEffect } from 'react';
import type { KPIs } from '../types';
import type { BulkUploadState } from '../utils/uploadQueue';
import { exportExcel } from '../api/client';
import { getExportButtonState } from '../utils/exportState';
import { Arc } from './Arc';

interface TopNavProps {
  kpis: KPIs | null;
  totalInvoices: number;
  visibleIds?: string[] | null;
  searchQuery?: string;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
  bulkState: BulkUploadState;
  onUploadFiles: (files: File[]) => void;
  onCancelUpload: () => void;
  onRetryFailed: () => void;
  onResetUpload: () => void;
  onOpenChat: () => void;
  onDeleteWorkspace?: () => void;
  showToast: (msg: string) => void;
}

export const TopNav: React.FC<TopNavProps> = ({
  kpis,
  totalInvoices,
  visibleIds,
  searchQuery,
  theme,
  onToggleTheme,
  bulkState,
  onUploadFiles,
  onCancelUpload,
  onRetryFailed,
  onResetUpload,
  onOpenChat,
  onDeleteWorkspace,
  showToast,
}) => {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [isExporting, setIsExporting] = useState(false);
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [focusedIndex, setFocusedIndex] = useState(0); // 0 = filtered, 1 = all

  const menuRef = useRef<HTMLDivElement>(null);
  const toggleBtnRef = useRef<HTMLButtonElement>(null);
  const item0Ref = useRef<HTMLButtonElement>(null);
  const item1Ref = useRef<HTMLButtonElement>(null);

  const effectiveVisibleIds = visibleIds !== null && visibleIds !== undefined ? visibleIds : [];
  const buttonState = getExportButtonState(visibleIds, totalInvoices);
  const { mode, isFiltered, visibleCount } = buttonState;
  const isZero = mode === 'zero';

  // Close menu on click outside
  useEffect(() => {
    if (!isMenuOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setIsMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [isMenuOpen]);

  // Focus management when menu opens or index changes
  useEffect(() => {
    if (isMenuOpen) {
      if (focusedIndex === 0) {
        item0Ref.current?.focus();
      } else {
        item1Ref.current?.focus();
      }
    }
  }, [isMenuOpen, focusedIndex]);

  const handleExportFiltered = async () => {
    setIsMenuOpen(false);
    if (visibleCount === 0) return;
    setIsExporting(true);
    try {
      await exportExcel({
        ids: effectiveVisibleIds,
        search: searchQuery,
      });
      showToast(`Exported ${visibleCount} filtered invoice${visibleCount === 1 ? '' : 's'}`);
    } catch (err: any) {
      console.error('Failed to export invoices:', err);
      showToast(err.message || 'Export failed');
    } finally {
      setIsExporting(false);
    }
  };

  const handleExportAll = async () => {
    setIsMenuOpen(false);
    setIsExporting(true);
    try {
      await exportExcel();
      showToast(`Exported all ${totalInvoices} invoices`);
    } catch (err: any) {
      console.error('Failed to export invoices:', err);
      showToast(err.message || 'Export failed');
    } finally {
      setIsExporting(false);
    }
  };

  const handleMenuKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      setIsMenuOpen(false);
      toggleBtnRef.current?.focus();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      setFocusedIndex((prev) => (prev + 1) % 2);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setFocusedIndex((prev) => (prev - 1 + 2) % 2);
    } else if (e.key === 'Tab') {
      setIsMenuOpen(false);
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    if (files.length > 0) {
      onUploadFiles(files);
    }
    setTimeout(() => {
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
    }, 500);
  };

  // Auto-revert finished (0 failures) after ~3.5s, cancelled after ~3.5s
  useEffect(() => {
    if (bulkState.status === 'finished' && bulkState.failed === 0) {
      const t = setTimeout(() => onResetUpload(), 3500);
      return () => clearTimeout(t);
    }
    if (bulkState.status === 'cancelled') {
      const t = setTimeout(() => onResetUpload(), 3500);
      return () => clearTimeout(t);
    }
  }, [bulkState.status, bulkState.failed, onResetUpload]);

  // Throttled aria-live polite announcement (at most once per second)
  const [liveProgressText, setLiveProgressText] = useState('');
  const lastLiveUpdateRef = useRef(0);
  useEffect(() => {
    let nextText = '';
    if (bulkState.status === 'running') {
      nextText = `Importing ${bulkState.done + bulkState.duplicates} of ${bulkState.total}`;
    } else if (bulkState.status === 'finished') {
      const parts: string[] = [];
      if (bulkState.done > 0 || (bulkState.duplicates === 0 && bulkState.failed === 0)) {
        parts.push(`${bulkState.done} imported`);
      }
      if (bulkState.duplicates > 0) {
        parts.push(`${bulkState.duplicates} already existed`);
      }
      if (bulkState.failed > 0) {
        parts.push(`${bulkState.failed} failed`);
      }
      nextText = parts.join(', ');
    } else if (bulkState.status === 'cancelled') {
      nextText = `${bulkState.done} imported, cancelled`;
    }

    if (!nextText) {
      setLiveProgressText('');
      return;
    }

    const now = Date.now();
    const elapsed = now - lastLiveUpdateRef.current;
    if (bulkState.status !== 'running' || elapsed >= 1000) {
      lastLiveUpdateRef.current = now;
      setLiveProgressText(nextText);
    } else {
      const t = setTimeout(() => {
        lastLiveUpdateRef.current = Date.now();
        setLiveProgressText(nextText);
      }, 1000 - elapsed);
      return () => clearTimeout(t);
    }
  }, [bulkState.status, bulkState.done, bulkState.failed, bulkState.total]);

  const stpRate = kpis?.stp_rate ?? 90.5;

  const renderFileIcon = () => (
    <svg viewBox="0 0 16 16" aria-hidden="true" width="14" height="14">
      <path
        d="M3 2.5h6.5l3.5 3.5v7.5a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.3"
      />
      <path d="M9.5 2.5v3.5h3.5" fill="none" stroke="currentColor" strokeWidth="1.3" />
      <path d="M5.5 8.5l5 0M5.5 11l3.5 0" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
    </svg>
  );

  return (
    <header className="top-nav" aria-label="Main Navigation">
      {/* Left: Brand & Processing Metrics */}
      <div className="nav-left">
        <div className="brand">
          <span className="brand-logo" aria-hidden="true">
            <svg viewBox="0 0 20 20" fill="none">
              <path
                d="M4 4.5A1.5 1.5 0 0 1 5.5 3h9A1.5 1.5 0 0 1 16 4.5v11.75a.75.75 0 0 1-1.22.583L12 14.5l-2.78 2.333a.75.75 0 0 1-.96 0L5.5 14.5l-1.78 1.493A.75.75 0 0 1 2.5 15.41V4.5A1.5 1.5 0 0 1 4 4.5z"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinejoin="round"
              />
              <path d="M6.5 7h7M6.5 10.5h4.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </span>
          <div className="brand-text">
            <span className="brand-title">FlowExtract</span>
            <span className="brand-badge">AP Studio</span>
          </div>
        </div>

        {totalInvoices > 0 && (
          <>
            <div className="nav-divider" aria-hidden="true" />

            <div className="nav-stat-pill" title={`${isFiltered ? `${visibleCount} of ${totalInvoices}` : totalInvoices} documents processed`}>
              <span className="stat-dot ok" aria-hidden="true" />
              <span><b>{stpRate.toFixed(1)}%</b> STP Verified</span>
              <span className="stat-count">({isFiltered ? `${visibleCount} of ${totalInvoices}` : totalInvoices} docs)</span>
            </div>
          </>
        )}
      </div>

      {/* Right: Actions, Theme, and Reviewer Profile */}
      <div className="nav-right">
        <button
          type="button"
          className="btn btn-secondary btn-sm nav-arc-btn"
          onClick={onOpenChat}
          aria-label="Open Arc chat"
          title="Ask Arc about your invoices"
        >
          <Arc state="ready" size="header" interactive className="nav-arc-avatar" />
          <span>Ask Arc</span>
        </button>

        {/* Export Excel (.xlsx) Action Button */}
        {isZero ? (
          <button
            type="button"
            className="btn btn-secondary btn-sm export-btn-disabled"
            disabled
            aria-disabled="true"
            title="No documents match current filters"
          >
            {renderFileIcon()}
            <span>Export Excel</span>
            <span className="export-count-pill">0</span>
          </button>
        ) : isFiltered ? (
          <div className="split-btn-group" ref={menuRef}>
            <button
              type="button"
              className="split-btn-main"
              onClick={handleExportFiltered}
              disabled={isExporting}
              title={`Export ${visibleCount} filtered invoice${visibleCount === 1 ? '' : 's'} to Microsoft Excel (.xlsx)`}
            >
              {isExporting ? (
                <>
                  <span className="spinner-sm" aria-hidden="true" />
                  <span>Exporting...</span>
                </>
              ) : (
                <>
                  {renderFileIcon()}
                  <span>Export Excel</span>
                  <span className="export-count-pill">{visibleCount}</span>
                </>
              )}
            </button>

            <div className="split-btn-divider" aria-hidden="true" />

            <button
              ref={toggleBtnRef}
              type="button"
              className="split-btn-toggle"
              onClick={() => {
                setIsMenuOpen((prev) => !prev);
                setFocusedIndex(0);
              }}
              disabled={isExporting}
              aria-haspopup="true"
              aria-expanded={isMenuOpen}
              aria-label="More export options"
              title="More export options"
            >
              <svg viewBox="0 0 16 16" aria-hidden="true" width="12" height="12">
                <path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>

            {isMenuOpen && (
              <div
                className="export-menu"
                role="menu"
                aria-label="Export options"
                onKeyDown={handleMenuKeyDown}
              >
                <button
                  ref={item0Ref}
                  type="button"
                  role="menuitem"
                  className={`export-menu-item ${focusedIndex === 0 ? 'focused' : ''}`}
                  onClick={handleExportFiltered}
                  tabIndex={focusedIndex === 0 ? 0 : -1}
                >
                  <span className="export-menu-check" aria-hidden="true">
                    <svg viewBox="0 0 16 16" fill="none" width="14" height="14">
                      <path d="M3.5 8.5l3 3 6-6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </span>
                  <div className="export-menu-content">
                    <span className="export-menu-title">Export filtered ({visibleCount})</span>
                    <span className="export-menu-subtitle">Current search, filters and sort order</span>
                  </div>
                </button>

                <button
                  ref={item1Ref}
                  type="button"
                  role="menuitem"
                  className={`export-menu-item ${focusedIndex === 1 ? 'focused' : ''}`}
                  onClick={handleExportAll}
                  tabIndex={focusedIndex === 1 ? 0 : -1}
                >
                  <span className="export-menu-check" aria-hidden="true" />
                  <div className="export-menu-content">
                    <span className="export-menu-title">Export all ({totalInvoices})</span>
                    <span className="export-menu-subtitle">Every invoice, ignoring filters</span>
                  </div>
                </button>
              </div>
            )}
          </div>
        ) : (
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={handleExportAll}
            disabled={isExporting}
            title="Export accounting summary and itemized lines to Microsoft Excel (.xlsx)"
          >
            {isExporting ? (
              <>
                <span className="spinner-sm" aria-hidden="true" />
                <span>Exporting...</span>
              </>
            ) : (
              <>
                {renderFileIcon()}
                <span>Export Excel</span>
              </>
            )}
          </button>
        )}

        {/* Import Invoice Button (idle / running / finished / cancelled) */}
        <span className="sr-only" aria-live="polite">{liveProgressText}</span>
        {bulkState.status === 'running' ? (
          (() => {
            const total = Math.max(bulkState.total, 1);
            const settled = bulkState.done + bulkState.duplicates + bulkState.failed;
            const donePct = Math.min(100, (settled / total) * 100);
            const inFlightPct = Math.min(100, ((settled + bulkState.activeFiles.length) / total) * 100);
            return (
              <div className="import-btn-running" title={`Importing ${bulkState.done + bulkState.duplicates} of ${bulkState.total}`}>
                <span>
                  Importing <span key={bulkState.done + bulkState.duplicates} className="import-count-fade">{bulkState.done + bulkState.duplicates}</span> / {bulkState.total}
                </span>
                <button
                  type="button"
                  className="import-cancel-btn"
                  onClick={onCancelUpload}
                  aria-label="Cancel remaining imports"
                  title="Cancel remaining imports"
                >
                  <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
                    <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  </svg>
                </button>
                <div className="import-hairline" aria-hidden="true">
                  <div className="import-hairline-inflight" style={{ width: `${inFlightPct}%` }} />
                  <div className="import-hairline-done" style={{ width: `${donePct}%` }} />
                </div>
              </div>
            );
          })()
        ) : bulkState.status === 'finished' && bulkState.failed > 0 ? (
          <div className="import-status-with-retry">
            <span>
              {bulkState.done} imported
              {bulkState.duplicates > 0 ? ` · ${bulkState.duplicates} existed` : ''}
              {` · ${bulkState.failed} failed`}
            </span>
            <button
              type="button"
              className="import-retry-btn"
              onClick={onRetryFailed}
              aria-label="Retry failed imports"
            >
              Retry
            </button>
          </div>
        ) : bulkState.status === 'finished' && bulkState.failed === 0 ? (
          <button
            type="button"
            className="btn btn-primary btn-sm import-btn"
            onClick={() => fileInputRef.current?.click()}
            title="Import invoices"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <span>
              {bulkState.done === 0 && bulkState.duplicates > 0
                ? `${bulkState.duplicates} already imported`
                : bulkState.duplicates > 0
                ? `${bulkState.done} imported · ${bulkState.duplicates} existed`
                : `${bulkState.done} imported`}
            </span>
          </button>
        ) : bulkState.status === 'cancelled' ? (
          <button
            type="button"
            className="btn btn-primary btn-sm import-btn"
            onClick={() => fileInputRef.current?.click()}
            title="Import invoices"
          >
            <span>{bulkState.done} imported, cancelled</span>
          </button>
        ) : (
          <button
            type="button"
            className="btn btn-primary btn-sm import-btn"
            onClick={() => fileInputRef.current?.click()}
            title="Upload and extract invoices (PDF, Image, EML)"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M8 3v7M5 5.5l3-2.5 3 2.5"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <path
                d="M3 10.5v1.5a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1v-1.5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
              />
            </svg>
            <span>Import Invoice</span>
          </button>
        )}

        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".pdf,.png,.jpg,.jpeg,.webp,.eml"
          onChange={handleFileChange}
          style={{ display: 'none' }}
        />

        <div className="nav-divider" aria-hidden="true" />

        {onDeleteWorkspace && totalInvoices > 0 && (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={onDeleteWorkspace}
            title="Delete all invoices and chat history in this workspace"
          >
            Delete my data
          </button>
        )}

        {/* Theme Toggle Button */}
        <button
          className="icon-btn"
          type="button"
          onClick={onToggleTheme}
          aria-label="Toggle theme"
          title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
        >
          {theme === 'dark' ? (
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M13.5 9.6A5.5 5.5 0 0 1 6.4 2.5a5.5 5.5 0 1 0 7.1 7.1z"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinejoin="round"
              />
            </svg>
          ) : (
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" strokeWidth="1.4" />
              <path
                d="M8 1.5v1.5M8 13v1.5M1.5 8h1.5M13 8h1.5M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
              />
            </svg>
          )}
        </button>
      </div>
    </header>
  );
};
