import React, { useState, useEffect } from 'react';
import type { InvoiceDetailResponse } from '../types';
import { ZoomIn, ZoomOut, RotateCcw, ExternalLink, ChevronLeft, ChevronRight, FileText } from 'lucide-react';
import { getPreviewUrl } from '../api/client';

interface ViewerProps {
  invoice: InvoiceDetailResponse | null;
  isLoading: boolean;
}

export const Viewer: React.FC<ViewerProps> = ({ invoice, isLoading }) => {
  const [page, setPage] = useState(0); // 0-based index
  const [zoom, setZoom] = useState(100);

  useEffect(() => {
    setPage(0);
    setZoom(100);
  }, [invoice?.id]);

  if (isLoading) {
    return (
      <div className="flex-1 flex items-center justify-center bg-slate-950 text-slate-500 font-mono text-xs">
        Loading document preview...
      </div>
    );
  }

  if (!invoice) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center bg-slate-950 text-slate-500 text-xs">
        <FileText className="w-10 h-10 text-slate-700 mb-2" />
        <p>Select a document from the queue to view source preview</p>
      </div>
    );
  }

  const isEmail = invoice.source_type.toLowerCase() === 'eml';
  const previewUrl = getPreviewUrl(invoice.id, page);
  const totalPages = invoice.pages_count || 1;

  return (
    <main className="flex-1 flex flex-col h-full bg-slate-950 overflow-hidden relative border-r border-slate-800">
      {/* Top Document Toolbar */}
      <div className="h-11 border-b border-slate-800 bg-slate-900/60 px-4 flex items-center justify-between text-xs text-slate-300 shrink-0">
        <div className="flex items-center gap-2 truncate max-w-sm">
          <span className="font-mono text-slate-300 text-[11px] truncate font-medium" title={invoice.source_file || invoice.id}>
            {invoice.source_file || `${invoice.id}.${invoice.source_type}`}
          </span>
          <span className="px-1.5 py-0.5 rounded bg-slate-800 text-[10px] text-slate-400 uppercase font-mono">
            {invoice.source_type}
          </span>
        </div>

        {/* Zoom & Page Controls */}
        <div className="flex items-center gap-3">
          {!isEmail && totalPages > 1 && (
            <div className="flex items-center gap-1 bg-slate-800/80 rounded px-1.5 py-0.5 border border-slate-700">
              <button
                disabled={page <= 0}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
                className="p-0.5 text-slate-400 hover:text-slate-100 disabled:opacity-30 disabled:hover:text-slate-400"
              >
                <ChevronLeft className="w-3.5 h-3.5" />
              </button>
              <span className="text-[11px] font-mono px-1">
                {page + 1} / {totalPages}
              </span>
              <button
                disabled={page >= totalPages - 1}
                onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
                className="p-0.5 text-slate-400 hover:text-slate-100 disabled:opacity-30 disabled:hover:text-slate-400"
              >
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          )}

          {!isEmail && (
            <div className="flex items-center gap-1 bg-slate-800/80 rounded px-1.5 py-0.5 border border-slate-700">
              <button
                onClick={() => setZoom((z) => Math.max(50, z - 15))}
                className="p-0.5 text-slate-400 hover:text-slate-100"
                title="Zoom Out"
              >
                <ZoomOut className="w-3.5 h-3.5" />
              </button>
              <span className="text-[11px] font-mono w-10 text-center">{zoom}%</span>
              <button
                onClick={() => setZoom((z) => Math.min(200, z + 15))}
                className="p-0.5 text-slate-400 hover:text-slate-100"
                title="Zoom In"
              >
                <ZoomIn className="w-3.5 h-3.5" />
              </button>
              <button
                onClick={() => setZoom(100)}
                className="p-0.5 text-slate-400 hover:text-slate-100 border-l border-slate-700 pl-1 ml-0.5"
                title="Reset Zoom"
              >
                <RotateCcw className="w-3 h-3" />
              </button>
            </div>
          )}

          {!isEmail && (
            <a
              href={previewUrl}
              target="_blank"
              rel="noreferrer"
              className="p-1 text-slate-400 hover:text-slate-200"
              title="Open raw image in new tab"
            >
              <ExternalLink className="w-3.5 h-3.5" />
            </a>
          )}
        </div>
      </div>

      {/* Preview Canvas Area */}
      <div className="flex-1 overflow-auto p-6 flex justify-center items-start bg-slate-950/80">
        {isEmail ? (
          <div className="max-w-2xl w-full bg-slate-900 border border-slate-800 rounded-lg p-6 font-mono text-xs text-slate-300 shadow-xl space-y-4">
            <div className="border-b border-slate-800 pb-3 space-y-1 text-slate-400 text-[11px]">
              <div><strong className="text-slate-200">Vendor:</strong> {invoice.invoice.vendor_name || 'Purchase Receipt'}</div>
              <div><strong className="text-slate-200">Date:</strong> {invoice.invoice.invoice_date || '—'}</div>
              <div><strong className="text-slate-200">Source:</strong> MIME RFC-822 (.eml)</div>
            </div>
            <div className="whitespace-pre-wrap font-sans text-xs text-slate-200 leading-relaxed max-h-[70vh] overflow-y-auto pr-2">
              {invoice.email_text || 'No message content could be extracted from email body.'}
            </div>
          </div>
        ) : (
          <div
            className="transition-all duration-150 shadow-2xl rounded border border-slate-800 bg-white inline-block max-w-full"
            style={{ width: `${zoom}%` }}
          >
            <img
              src={previewUrl}
              alt={`Page ${page + 1}`}
              className="w-full h-auto block rounded"
              loading="lazy"
            />
          </div>
        )}
      </div>
    </main>
  );
};

