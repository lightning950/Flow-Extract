import React from 'react';
import type { KPIs } from '../types';
import { Download, Zap, AlertCircle, FileText, CheckCircle2, TrendingUp } from 'lucide-react';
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
    <header className="h-16 border-b border-slate-800 bg-slate-900/95 backdrop-blur-md px-6 flex items-center justify-between select-none shrink-0 z-20 shadow-md">
      {/* Brand & Identity */}
      <div className="flex items-center gap-3">
        <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-orange-500 to-amber-500 flex items-center justify-center text-slate-950 font-black shadow-md shadow-orange-500/20">
          <Zap className="w-5 h-5 fill-slate-950" />
        </div>
        <div>
          <div className="flex items-center gap-2">
            <span className="font-extrabold text-slate-50 text-base tracking-tight font-sans">
              SWIFT<span className="text-orange-500">AP</span>
            </span>
            <span className="text-xs uppercase font-mono tracking-wider px-2 py-0.5 rounded-full bg-orange-500/15 text-orange-400 border border-orange-500/30 font-semibold">
              Live Auditor
            </span>
          </div>
          <p className="text-xs text-slate-400 font-medium">Automated Extraction & Statutory Compliance Engine</p>
        </div>
      </div>

      {/* KPI Ribbon - Swiggy/Zomato High-Energy Style */}
      {kpis ? (
        <div className="hidden lg:flex items-center gap-3">
          {/* Total Queue Card */}
          <div className="flex items-center gap-2.5 px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs">
            <div className="w-6 h-6 rounded-md bg-slate-800 flex items-center justify-center text-slate-300">
              <FileText className="w-3.5 h-3.5" />
            </div>
            <div>
              <div className="text-[11px] text-slate-400 font-medium">Total Docs</div>
              <div className="font-bold text-slate-100 font-mono leading-none">{kpis.total_docs}</div>
            </div>
          </div>

          {/* STP Auto-Approval Pill */}
          <div className="flex items-center gap-2.5 px-3 py-1.5 rounded-lg bg-emerald-950/40 border border-emerald-500/30 text-xs shadow-sm shadow-emerald-950/30">
            <div className="w-6 h-6 rounded-md bg-emerald-500/20 text-emerald-400 flex items-center justify-center">
              <CheckCircle2 className="w-3.5 h-3.5" />
            </div>
            <div>
              <div className="text-[11px] text-emerald-400 font-medium flex items-center gap-1">
                STP Auto-Pass
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
              </div>
              <div className="font-black text-emerald-300 font-mono leading-none text-sm">
                {kpis.stp_rate.toFixed(1)}%
              </div>
            </div>
          </div>

          {/* Review Required Pill */}
          <div
            className={`flex items-center gap-2.5 px-3 py-1.5 rounded-lg border text-xs transition ${
              kpis.needs_review > 0
                ? 'bg-orange-950/40 border-orange-500/40 shadow-sm shadow-orange-950/30'
                : 'bg-slate-950 border-slate-800'
            }`}
          >
            <div
              className={`w-6 h-6 rounded-md flex items-center justify-center ${
                kpis.needs_review > 0 ? 'bg-orange-500/20 text-orange-400' : 'bg-slate-800 text-slate-400'
              }`}
            >
              <AlertCircle className="w-3.5 h-3.5" />
            </div>
            <div>
              <div className="text-[11px] text-slate-400 font-medium">Needs Attention</div>
              <div
                className={`font-black font-mono leading-none text-sm ${
                  kpis.needs_review > 0 ? 'text-orange-400' : 'text-slate-300'
                }`}
              >
                {kpis.needs_review} {kpis.needs_review === 1 ? 'doc' : 'docs'}
              </div>
            </div>
          </div>

          {/* Total Spend */}
          <div className="flex items-center gap-2.5 px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs">
            <div className="w-6 h-6 rounded-md bg-amber-500/20 text-amber-400 flex items-center justify-center">
              <TrendingUp className="w-3.5 h-3.5" />
            </div>
            <div>
              <div className="text-[11px] text-slate-400 font-medium">Processed Spend</div>
              <div className="font-bold text-amber-300 font-mono leading-none text-xs">
                {formatCurrency(kpis.total_spend_inr, 'INR')}{' '}
                <span className="text-slate-500 font-normal">/</span>{' '}
                {formatCurrency(kpis.total_spend_usd, 'USD')}
              </div>
            </div>
          </div>
        </div>
      ) : (
        <div className="text-xs text-slate-500 font-mono animate-pulse">Syncing metrics...</div>
      )}

      {/* Primary Actions */}
      <div className="flex items-center gap-3">
        <a
          href={getExportUrl()}
          download
          className="inline-flex items-center gap-2 px-3.5 py-2 rounded-lg text-xs font-bold bg-gradient-to-r from-orange-500 to-amber-500 hover:from-orange-400 hover:to-amber-400 text-slate-950 shadow-md shadow-orange-500/20 transition-all transform active:scale-95"
        >
          <Download className="w-4 h-4" />
          <span>Export Accounting ZIP</span>
        </a>
      </div>
    </header>
  );
};
