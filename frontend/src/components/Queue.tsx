import React, { useState } from 'react';
import type { InvoiceSummaryItem } from '../types';
import { Search, AlertTriangle, CheckCircle, FileCode, Mail, Image as ImageIcon } from 'lucide-react';

interface QueueProps {
  invoices: InvoiceSummaryItem[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  isLoading: boolean;
}

export const Queue: React.FC<QueueProps> = ({
  invoices,
  selectedId,
  onSelect,
  isLoading,
}) => {
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<'ALL' | 'NEEDS_REVIEW' | 'APPROVED'>('ALL');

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

  const getDocIcon = (type: string) => {
    const t = type.toLowerCase();
    if (t === 'eml') return <Mail className="w-3.5 h-3.5 text-sky-400" />;
    if (['png', 'jpg', 'jpeg', 'webp', 'image'].includes(t)) {
      return <ImageIcon className="w-3.5 h-3.5 text-violet-400" />;
    }
    return <FileCode className="w-3.5 h-3.5 text-slate-400" />;
  };

  const formatAmount = (val: number | null, cur: string) => {
    if (val === null || val === undefined) return '—';
    const symbol = cur === 'USD' ? '$' : cur === 'MYR' ? 'RM ' : '₹';
    return `${symbol}${val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  };

  return (
    <aside className="w-80 border-r border-slate-800 bg-slate-900/50 flex flex-col h-full shrink-0 select-none">
      {/* Search Header */}
      <div className="p-3 border-b border-slate-800 space-y-2">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            placeholder="Search vendor or invoice..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full bg-slate-950 border border-slate-800 rounded-md pl-9 pr-3 py-1.5 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition"
          />
        </div>

        {/* Filter Tabs */}
        <div className="grid grid-cols-3 gap-1 p-0.5 bg-slate-950 rounded-lg border border-slate-800 text-[11px]">
          <button
            onClick={() => setFilter('ALL')}
            className={`py-1 rounded font-medium transition ${
              filter === 'ALL'
                ? 'bg-slate-800 text-slate-100 shadow-sm'
                : 'text-slate-400 hover:text-slate-200'
            }`}
          >
            All ({invoices.length})
          </button>
          <button
            onClick={() => setFilter('NEEDS_REVIEW')}
            className={`py-1 rounded font-medium transition flex items-center justify-center gap-1 ${
              filter === 'NEEDS_REVIEW'
                ? 'bg-amber-950/60 text-amber-300 border border-amber-800/60'
                : 'text-slate-400 hover:text-amber-400'
            }`}
          >
            Review ({needsReviewCount})
          </button>
          <button
            onClick={() => setFilter('APPROVED')}
            className={`py-1 rounded font-medium transition ${
              filter === 'APPROVED'
                ? 'bg-emerald-950/60 text-emerald-300 border border-emerald-800/60'
                : 'text-slate-400 hover:text-emerald-400'
            }`}
          >
            Passed ({approvedCount})
          </button>
        </div>
      </div>

      {/* Invoice List */}
      <div className="flex-1 overflow-y-auto divide-y divide-slate-800/60">
        {isLoading && invoices.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500 font-mono">
            Loading queue...
          </div>
        ) : filtered.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            No matching documents found.
          </div>
        ) : (
          filtered.map((inv) => {
            const isSelected = inv.id === selectedId;

            return (
              <div
                key={inv.id}
                onClick={() => onSelect(inv.id)}
                className={`p-3 cursor-pointer transition text-left relative ${
                  isSelected
                    ? 'bg-indigo-950/30 border-l-2 border-indigo-500'
                    : 'hover:bg-slate-800/40 border-l-2 border-transparent'
                }`}
              >
                <div className="flex items-start justify-between gap-2 mb-1">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="shrink-0">{getDocIcon(inv.source_type)}</span>
                    <span
                      className={`text-xs font-medium truncate ${
                        isSelected ? 'text-indigo-200 font-semibold' : 'text-slate-200'
                      }`}
                      title={inv.vendor_name}
                    >
                      {inv.vendor_name || 'Unknown Vendor'}
                    </span>
                  </div>
                  <span className="text-xs font-mono font-semibold text-slate-100 shrink-0">
                    {formatAmount(inv.total, inv.currency)}
                  </span>
                </div>

                <div className="flex items-center justify-between text-[11px] text-slate-400">
                  <span className="font-mono text-slate-400 truncate max-w-[130px]">
                    #{inv.invoice_number || 'UNKNOWN'}
                  </span>
                  <span>{inv.invoice_date || '—'}</span>
                </div>

                {/* Status indicator row */}
                <div className="mt-1.5 flex items-center justify-between text-[10px]">
                  {inv.needs_review ? (
                    <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-400 border border-amber-500/20 font-medium">
                      <AlertTriangle className="w-2.5 h-2.5" />
                      {inv.issues_count} {inv.issues_count === 1 ? 'issue' : 'issues'}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 text-emerald-400 font-medium">
                      <CheckCircle className="w-2.5 h-2.5" />
                      {inv.human_reviewed ? 'Human Verified' : 'STP Verified'}
                    </span>
                  )}
                  <span className="text-[10px] text-slate-500 font-mono uppercase">
                    {inv.source_type}
                  </span>
                </div>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
};

