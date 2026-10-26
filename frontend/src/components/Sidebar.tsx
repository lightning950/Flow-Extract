import React from 'react';
import type { KPIs } from '../types';
import { getExportUrl } from '../api/client';

interface SidebarProps {
  kpis: KPIs | null;
  activeFilter: string;
  onSelectFilter: (f: string) => void;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  kpis,
  activeFilter,
  onSelectFilter,
  theme,
  onToggleTheme,
}) => {
  const needsReviewCount = kpis?.needs_review ?? 0;
  const totalDocs = kpis?.total_docs ?? 42;
  const quotaLimit = 2000;
  const quotaPercent = Math.min(100, Math.round((totalDocs / quotaLimit) * 100));

  return (
    <nav className="sidebar" aria-label="Main">
      {/* Workspace Switcher */}
      <button className="org" type="button" aria-label="Switch workspace">
        <span className="org-logo" aria-hidden="true">
          <svg viewBox="0 0 20 20">
            <path
              d="M5 6h10M5 10h10M5 14h6"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
            />
          </svg>
        </span>
        <span className="org-text nav-label">
          <strong>Seamless Labs</strong>
          <span>Accounts payable</span>
        </span>
        <svg className="nav-label chev" viewBox="0 0 16 16" aria-hidden="true">
          <path
            d="M5 6l3-3 3 3M5 10l3 3 3-3"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>

      {/* Quick Search */}
      <button className="cmdk" type="button" onClick={() => document.getElementById('search-input')?.focus()}>
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
          <path d="M10.5 10.5L14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
        <span className="nav-label">Search</span>
        <span className="nav-label kbd-group">
          <kbd>Ctrl</kbd>
          <kbd>K</kbd>
        </span>
      </button>

      {/* Primary Navigation */}
      <ul className="nav">
        <li>
          <a
            href="#inbox"
            onClick={(e) => { e.preventDefault(); onSelectFilter('ALL'); }}
            className={`nav-item ${activeFilter === 'ALL' || activeFilter === 'NEEDS_REVIEW' || activeFilter === 'APPROVED' ? 'active' : ''}`}
            aria-current="page"
            title="Inbox"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M2 9.5l1.6-5.2A1 1 0 0 1 4.6 3.5h6.8a1 1 0 0 1 1 .8L14 9.5V12a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1z M2 9.5h3.5l1 1.5h3l1-1.5H14"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinejoin="round"
              />
            </svg>
            <span className="nav-label">Inbox</span>
            {needsReviewCount > 0 && (
              <span className="nav-count nav-label" id="nav-count">
                {needsReviewCount}
              </span>
            )}
          </a>
        </li>
        <li>
          <a href="#bills" onClick={(e) => e.preventDefault()} className="nav-item" title="Bills">
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M4 1.8h8v12.4l-2-1.2-2 1.2-2-1.2-2 1.2z M6 5.5h4M6 8.5h4"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            </svg>
            <span className="nav-label">Bills</span>
          </a>
        </li>
        <li>
          <a href="#vendors" onClick={(e) => e.preventDefault()} className="nav-item" title="Vendors">
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M2.5 13.5V6l5.5-3.5L13.5 6v7.5z M6 13.5v-4h4v4"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinejoin="round"
              />
            </svg>
            <span className="nav-label">Vendors</span>
          </a>
        </li>
        <li>
          <a href="#payments" onClick={(e) => e.preventDefault()} className="nav-item" title="Payments">
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <rect
                x="1.8"
                y="3.5"
                width="12.4"
                height="9"
                rx="1.5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
              />
              <path d="M1.8 6.5h12.4M4.5 10h2" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            </svg>
            <span className="nav-label">Payments</span>
          </a>
        </li>
        <li>
          <a href={getExportUrl()} download className="nav-item" title="Exports">
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M8 2v8m0-8L5 5m3-3l3 3M3 9.5V13h10V9.5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
            <span className="nav-label">Exports</span>
          </a>
        </li>
      </ul>

      {/* Saved Views */}
      <div className="nav-section nav-label">Saved views</div>
      <ul className="nav">
        <li>
          <a
            href="#review"
            onClick={(e) => { e.preventDefault(); onSelectFilter('NEEDS_REVIEW'); }}
            className="nav-item"
            title="Needs review"
          >
            <span className="view-dot" style={{ ['--c' as any]: 'var(--warn-dot)' }}></span>
            <span className="nav-label">Needs review</span>
          </a>
        </li>
        <li>
          <a
            href="#verified"
            onClick={(e) => { e.preventDefault(); onSelectFilter('APPROVED'); }}
            className="nav-item"
            title="STP Verified"
          >
            <span className="view-dot" style={{ ['--c' as any]: 'var(--ok-dot)' }}></span>
            <span className="nav-label">STP Verified</span>
          </a>
        </li>
        <li>
          <a
            href="#all"
            onClick={(e) => { e.preventDefault(); onSelectFilter('ALL'); }}
            className="nav-item"
            title="All documents"
          >
            <span className="view-dot" style={{ ['--c' as any]: 'var(--brand)' }}></span>
            <span className="nav-label">All documents</span>
          </a>
        </li>
      </ul>

      {/* Footer / Usage & Profile */}
      <div className="sidebar-foot">
        <div className="usage nav-label">
          <div className="usage-head">
            <span>Quota used</span>
            <b>{totalDocs} / {quotaLimit.toLocaleString()}</b>
          </div>
          <div
            className="usage-bar"
            role="progressbar"
            aria-valuenow={quotaPercent}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-label="Quota used"
          >
            <span style={{ width: `${Math.max(4, quotaPercent)}%` }}></span>
          </div>
        </div>

        <div className="me">
          <span className="avatar" aria-hidden="true">
            AK
          </span>
          <span className="nav-label me-text">
            <strong>Aditya K.</strong>
            <span>Reviewer</span>
          </span>
          <button
            className="icon-btn nav-label"
            id="theme-toggle"
            type="button"
            onClick={onToggleTheme}
            aria-label="Toggle dark mode"
            title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}
          >
            {theme === 'dark' ? (
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" strokeWidth="1.4" />
                <path d="M8 1.5v1.5M8 13v1.5M1.5 8h1.5M13 8h1.5M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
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
        </div>
      </div>
    </nav>
  );
};

