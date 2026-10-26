import React, { useRef } from 'react';
import type { KPIs } from '../types';
import { getExportExcelUrl } from '../api/client';

interface TopNavProps {
  kpis: KPIs | null;
  totalInvoices: number;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
  onUploadFile: (file: File) => void;
  isUploading: boolean;
  uploadFileName: string;
}

export const TopNav: React.FC<TopNavProps> = ({
  kpis,
  totalInvoices,
  theme,
  onToggleTheme,
  onUploadFile,
  isUploading,
  uploadFileName,
}) => {
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      onUploadFile(file);
    }
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const stpRate = kpis?.stp_rate ?? 90.5;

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

        <div className="nav-stat-pill" title={`${totalInvoices} documents processed`}>
          <span className="stat-dot ok" aria-hidden="true" />
          <span><b>{stpRate.toFixed(1)}%</b> STP Verified</span>
          <span className="stat-count">({totalInvoices} docs)</span>
        </div>
      </div>

      {/* Right: Actions, Theme, and Reviewer Profile */}
      <div className="nav-right">
        {/* Export Excel (.xlsx) */}
        <a
          href={getExportExcelUrl()}
          className="btn btn-secondary btn-sm"
          download="invoices_export.xlsx"
          title="Export accounting summary and itemized lines to Microsoft Excel (.xlsx)"
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path
              d="M3 2.5h6.5l3.5 3.5v7.5a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.3"
            />
            <path d="M9.5 2.5v3.5h3.5" fill="none" stroke="currentColor" strokeWidth="1.3" />
            <path d="M5.5 8.5l5 0M5.5 11l3.5 0" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" />
          </svg>
          <span>Export Excel</span>
        </a>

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
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <path
                  d="M3 10.5v2a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1v-2"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.3"
                  strokeLinecap="round"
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
          style={{ display: 'none' }}
          onChange={handleFileChange}
        />

        <div className="nav-divider" aria-hidden="true" />

        {/* Theme Toggle */}
        <button
          className="icon-btn"
          type="button"
          onClick={onToggleTheme}
          aria-label="Toggle dark mode"
          title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
        >
          {theme === 'dark' ? (
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" strokeWidth="1.4" />
              <path
                d="M8 1.5v1.5M8 13v1.5M1.5 8h1.5M13 8h1.5M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
              />
            </svg>
          ) : (
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M13.5 9.6A5.5 5.5 0 0 1 6.4 2.5a5.5 5.5 0 1 0 7.1 7.1z"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinejoin="round"
              />
            </svg>
          )}
        </button>

        {/* Reviewer Monogram */}
        <div className="nav-user" title="Aditya K. • Reviewer">
          <span className="avatar">AK</span>
        </div>
      </div>
    </header>
  );
};

