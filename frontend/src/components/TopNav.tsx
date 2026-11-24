import React, { useRef, useState, useEffect } from 'react';
import type { KPIs } from '../types';
import { exportExcel } from '../api/client';
import { getExportButtonState } from '../utils/exportState';

interface TopNavProps {
  kpis: KPIs | null;
  totalInvoices: number;
  visibleIds?: string[] | null;
  searchQuery?: string;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
  onUploadFile: (file: File) => void;
  isUploading: boolean;
  uploadFileName: string;
  showToast: (msg: string) => void;
}

export const TopNav: React.FC<TopNavProps> = ({
  kpis,
  totalInvoices,
  visibleIds,
  searchQuery,
  theme,
  onToggleTheme,
  onUploadFile,
  isUploading,
  uploadFileName,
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
    const file = e.target.files?.[0];
    if (file) {
      onUploadFile(file);
    }
    setTimeout(() => {
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
    }, 500);
  };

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

        <div className="nav-divider" aria-hidden="true" />

        <div className="nav-stat-pill" title={`${isFiltered ? `${visibleCount} of ${totalInvoices}` : totalInvoices} documents processed`}>
          <span className="stat-dot ok" aria-hidden="true" />
          <span><b>{stpRate.toFixed(1)}%</b> STP Verified</span>
          <span className="stat-count">({isFiltered ? `${visibleCount} of ${totalInvoices}` : totalInvoices} docs)</span>
        </div>
      </div>

      {/* Right: Actions, Theme, and Reviewer Profile */}
      <div className="nav-right">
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

        {/* Import Invoice Button */}
        <button
          type="button"
          className="btn btn-primary btn-sm"
          onClick={() => fileInputRef.current?.click()}
          disabled={isUploading}
          title="Upload and extract invoice (PDF, Image, EML)"
        >
          {isUploading ? (
            <>
              <span className="spinner-sm" aria-hidden="true" />
              <span>Extracting {uploadFileName ? `${uploadFileName.slice(0, 12)}...` : '...'}</span>
            </>
          ) : (
            <>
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
            </>
          )}
        </button>

        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,.png,.jpg,.jpeg,.webp,.eml"
          onChange={handleFileChange}
          style={{ display: 'none' }}
        />

        {/* Theme Toggle Button */}
        <button
          type="button"
          className="btn btn-secondary btn-sm icon-only"
          onClick={onToggleTheme}
          title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
          aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
        >
          {theme === 'dark' ? (
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M8 3a5 5 0 1 0 5 5 5 5 0 0 0-5-5zm0 8.5A3.5 3.5 0 1 1 11.5 8 3.5 3.5 0 0 1 8 11.5z"
                fill="currentColor"
              />
            </svg>
          ) : (
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M8 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM8 1v2M8 13v2M1 8h2M13 8h2M3.05 3.05l1.41 1.41M11.54 11.54l1.41 1.41M3.05 12.95l1.41-1.41M11.54 4.46l1.41-1.41"
                stroke="currentColor"
                strokeWidth="1.3"
                strokeLinecap="round"
              />
            </svg>
          )}
        </button>

        <div className="nav-divider" aria-hidden="true" />

        {/* Reviewer Profile */}
        <div className="user-profile" title="Current Reviewer: Priya Sharma (AP Finance)">
          <span className="user-avatar" aria-hidden="true">
            PS
          </span>
          <div className="user-info">
            <span className="user-name">Priya Sharma</span>
            <span className="user-role">AP Finance</span>
          </div>
        </div>
      </div>
    </header>
  );
};
