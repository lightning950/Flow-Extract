import React from 'react';
import type { KPIs } from '../types';
import { Download, ShieldCheck, AlertCircle, FileText, CheckCircle2 } from 'lucide-react';
import { getExportUrl } from '../api/client';

interface HeaderProps {
  kpis: KPIs | null;
  onRefresh?: () => void;
}

export const Header: React.FC<HeaderProps> = ({ kpis }) => {
  const formatCurrency = (val: number, cur: string) => {
    if (cur === 'INR') {
      return `₹${val.toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
    }
    return `$${val.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;
  };

  return (
    <header className="h-16 border-b border-slate-800 bg-slate-900/90 backdrop-blur px-6 flex items-center justify-between select-none shrink-0 z-20">
      {/* Brand & Title */}
      <div className="flex items-center gap-3">
        <div className="w-8 h-8 rounded-lg bg-indigo-600/20 border border-indigo-500/40 flex items-center justify-center text-indigo-400">
          <ShieldCheck className="w-5 h-5" />
        </div>
        <div>
          <div className="flex items-center gap-2">
            <span className="font-semibold text-slate-100 text-sm tracking-tight">LEDGER STREAM</span>
            <span className="text-[10px] uppercase font-mono tracking-wider px-1.5 py-0.5 rounded bg-indigo-500/10 text-indigo-400 border border-indigo-500/20 font-medium">
              Enterprise AP
            </span>
          </div>
          <p className="text-[11px] text-slate-400 leading-none">Automated Extraction & Compliance Pipeline</p>
        </div>
      </div>

      {/* KPI Ribbon */}
      {kpis ? (
        <div className="hidden md:flex items-center gap-6 text-xs font-mono">
          <div className="flex items-center gap-2">
            <FileText className="w-3.5 h-3.5 text-slate-500" />
            <span className="text-slate-400 font-sans">Queue:</span>
            <span className="font-semibold text-slate-200">{kpis.total_docs}</span>
          </div>

          <div className="h-4 w-px bg-slate-800" />

          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
            <span className="text-slate-400 font-sans">STP Rate:</span>
            <span className="font-semibold text-emerald-400">{kpis.stp_rate.toFixed(1)}%</span>
          </div>

          <div className="h-4 w-px bg-slate-800" />

          <div className="flex items-center gap-2">
            <AlertCircle className={`w-3.5 h-3.5 ${kpis.needs_review > 0 ? 'text-amber-400' : 'text-slate-500'}`} />
            <span className="text-slate-400 font-sans">Review:</span>
            <span className={`font-semibold ${kpis.needs_review > 0 ? 'text-amber-400' : 'text-slate-400'}`}>
              {kpis.needs_review}
            </span>
          </div>

          <div className="h-4 w-px bg-slate-800" />

          <div className="flex items-center gap-2">
            <span className="text-slate-400 font-sans">Spend:</span>
            <span className="font-semibold text-slate-200">{formatCurrency(kpis.total_spend_inr, 'INR')}</span>
            <span className="text-slate-600">/</span>
            <span className="font-semibold text-slate-400">{formatCurrency(kpis.total_spend_usd, 'USD')}</span>
          </div>
        </div>
      ) : (
        <div className="text-xs text-slate-500 font-mono animate-pulse">Syncing metrics...</div>
      )}

      {/* Actions */}
      <div className="flex items-center gap-3">
        <a
          href={getExportUrl()}
          download
          className="inline-flex items-center gap-2 px-3 py-1.5 rounded-md text-xs font-medium bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition"
        >
          <Download className="w-3.5 h-3.5" />
          <span>Export CSV Zip</span>
        </a>
      </div>
    </header>
  );
};

