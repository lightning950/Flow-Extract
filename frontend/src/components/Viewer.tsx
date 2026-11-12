import React, { useState, useEffect } from 'react';
import type { InvoiceDetailResponse } from '../types';
import { getPreviewUrl } from '../api/client';

interface ViewerProps {
  invoice: InvoiceDetailResponse | null;
  isLoading: boolean;
}

export const Viewer: React.FC<ViewerProps> = ({ invoice, isLoading }) => {
  const [page, setPage] = useState(0); // 0-based index
  const [zoom, setZoom] = useState(100);
  const [rotation, setRotation] = useState(0); // 0, 90, 180, 270

  useEffect(() => {
    setPage(0);
    setZoom(100);
    setRotation(0);
  }, [invoice?.id]);

  if (isLoading) {
    return (
      <div className="viewer" aria-label="Source document">
        <div style={{ flex: 1, display: 'grid', placeItems: 'center', color: 'var(--text-3)', fontSize: 'var(--fs-sm)' }}>
          Rendering document preview...
        </div>
      </div>
    );
  }

  if (!invoice) {
    return (
      <div className="viewer" aria-label="Source document">
        <div style={{ flex: 1, display: 'grid', placeItems: 'center', color: 'var(--text-3)', fontSize: 'var(--fs-sm)' }}>
          No document selected.
        </div>
      </div>
    );
  }

  const isEmail = invoice.source_type.toLowerCase() === 'eml';
  const previewUrl = getPreviewUrl(invoice.id, page);
  const totalPages = invoice.pages_count || 1;

  const handleRotate = () => {
    setRotation((r) => (r + 90) % 360);
  };

  return (
    <div className="viewer" aria-label="Source document">
      {/* Top File Chip Bar */}
      <div className="viewer-top">
        <span className="file-chip">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path
              d="M4 1.8h5.2L12.2 4.8v9.4H4z M9 1.8v3.2h3.2"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.3"
              strokeLinejoin="round"
            />
          </svg>
          <span id="file-name" title={invoice.source_file || invoice.id}>
            {invoice.source_file || `${invoice.id}.${invoice.source_type}`}
          </span>
          <span className="file-pages" id="file-pages">
            {invoice.source_type.toUpperCase()} • {totalPages} {totalPages === 1 ? 'page' : 'pages'}
          </span>
        </span>

        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          {/* Rotate Document Button */}
          {!isEmail && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={handleRotate}
              title="Rotate document 90°"
              aria-label="Rotate document 90°"
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path
                  d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9L14 2.5v4h-4l1.8-1.8A4 4 0 1 0 12 8"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.3"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              <span>Rotate</span>
            </button>
          )}

          <a
            href={previewUrl}
            target="_blank"
            rel="noreferrer"
            className="btn btn-ghost btn-sm"
          >
            <span>Open original</span>
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M9 3h4v4M13 3L7.5 8.5M11 9.5V13H3V5h3.5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </a>
        </div>
      </div>

      {/* Canvas Area */}
      <div className="canvas marks-on" id="canvas">
        <div className="page-wrap" id="page-wrap">
          {isEmail ? (
            <div className="doc">
              <div className="head">
                <div>
                  <h3>{invoice.invoice.vendor_name || 'Purchase Receipt'}</h3>
                  <div className="sub">MIME RFC-822 Message Body</div>
                </div>
                <div className="kind">
                  <div>Electronic Receipt</div>
                  <div className="sub">{invoice.invoice.invoice_date || '—'}</div>
                </div>
              </div>
              {(() => {
                const raw = invoice.email_text || '';
                const sepIdx = raw.indexOf('--- Receipt Body ---');
                const headers = sepIdx >= 0 ? raw.slice(0, sepIdx).trim() : '';
                const body = sepIdx >= 0 ? raw.slice(sepIdx + '--- Receipt Body ---'.length).trim() : raw.trim();
                return (
                  <>
                    {headers && (
                      <div className="doc-email-headers">{headers}</div>
                    )}
                    {body ? (
                      <div className="doc-email-body">{body}</div>
                    ) : (
                      <div className="doc-email-body">No message content could be extracted from email body.</div>
                    )}
                  </>
                );
              })()}
            </div>
          ) : (
            <div
              style={{
                width: `${zoom}%`,
                margin: '0 auto',
                transform: rotation ? `rotate(${rotation}deg)` : undefined,
                transformOrigin: 'center center',
                transition: 'width 0.12s ease, transform 0.15s ease',
              }}
            >
              <img
                src={previewUrl}
                alt={`Page ${page + 1}`}
                style={{
                  width: '100%',
                  height: 'auto',
                  display: 'block',
                  borderRadius: '4px',
                  boxShadow: '0 1px 3px rgba(0,0,0,0.1), 0 10px 28px -10px rgba(0,0,0,0.18)',
                  background: '#FFFFFF',
                }}
                loading="lazy"
              />
            </div>
          )}
        </div>
      </div>

      {/* Floating Dock Toolbar */}
      {!isEmail && (
        <div className="dock" role="toolbar" aria-label="Document tools">
          <button
            className="icon-btn"
            disabled={page <= 0}
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            aria-label="Previous page"
            style={{ opacity: page <= 0 ? 0.35 : 1 }}
          >
            <svg viewBox="0 0 16 16">
              <path d="M10 4L6 8l4 4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
          <span className="dock-val" id="page-label">
            {page + 1} / {totalPages}
          </span>
          <button
            className="icon-btn"
            disabled={page >= totalPages - 1}
            onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
            aria-label="Next page"
            style={{ opacity: page >= totalPages - 1 ? 0.35 : 1 }}
          >
            <svg viewBox="0 0 16 16">
              <path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>

          <span className="dock-sep"></span>

          <button
            className="icon-btn"
            id="zoom-out"
            onClick={() => setZoom((z) => Math.max(50, z - 15))}
            aria-label="Zoom out"
          >
            <svg viewBox="0 0 16 16">
              <path d="M4 8h8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
          <span className="dock-val" id="zoom-label">
            {zoom}%
          </span>
          <button
            className="icon-btn"
            id="zoom-in"
            onClick={() => setZoom((z) => Math.min(200, z + 15))}
            aria-label="Zoom in"
          >
            <svg viewBox="0 0 16 16">
              <path d="M4 8h8M8 4v8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      )}
    </div>
  );
};
