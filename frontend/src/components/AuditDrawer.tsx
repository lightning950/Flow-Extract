import React, { useState, useEffect } from 'react';
import type { InvoiceDetailResponse, InvoiceData, LineItem } from '../types';
import {
  AlertTriangle,
  CheckCircle,
  Save,
  Check,
  Plus,
  Trash2,
  FileCheck2,
  DollarSign,
  Building,
  Hash,
} from 'lucide-react';
import { saveInvoiceCorrection } from '../api/client';

interface AuditDrawerProps {
  invoice: InvoiceDetailResponse | null;
  onUpdated: (updated: InvoiceDetailResponse) => void;
}

export const AuditDrawer: React.FC<AuditDrawerProps> = ({ invoice, onUpdated }) => {
  const [formData, setFormData] = useState<Partial<InvoiceData>>({});
  const [lineItems, setLineItems] = useState<LineItem[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const [saveSuccess, setSaveSuccess] = useState(false);

  useEffect(() => {
    if (invoice && invoice.invoice) {
      const inv = invoice.invoice;
      setFormData({
        vendor_name: inv.vendor_name || '',
        vendor_gstin: inv.vendor_gstin || '',
        customer_gstin: inv.customer_gstin || '',
        invoice_number: inv.invoice_number || '',
        invoice_date: inv.invoice_date || '',
        currency: inv.currency || 'INR',
        pricing_structure: inv.pricing_structure || 'tax_exclusive',
        document_type: inv.document_type || 'invoice',
        subtotal: inv.subtotal,
        tax: inv.tax,
        cgst: inv.cgst,
        sgst: inv.sgst,
        igst: inv.igst,
        total: inv.total,
      });
      setLineItems(inv.line_items ? [...inv.line_items] : []);
      setSaveSuccess(false);
    }
  }, [invoice]);

  if (!invoice) {
    return (
      <aside className="w-[480px] bg-slate-900 border-l border-slate-800 p-6 flex items-center justify-center text-slate-500 text-xs shrink-0 select-none">
        No document selected.
      </aside>
    );
  }

  const handleInputChange = (field: keyof InvoiceData, value: any) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
  };

  const handleLineItemChange = (index: number, field: keyof LineItem, value: any) => {
    const updated = [...lineItems];
    updated[index] = { ...updated[index], [field]: value };

    // Auto-calculate line item total if quantity or unit_price changes
    if (field === 'quantity' || field === 'unit_price') {
      const q = field === 'quantity' ? parseFloat(value) : (updated[index].quantity || 0);
      const u = field === 'unit_price' ? parseFloat(value) : (updated[index].unit_price || 0);
      if (!isNaN(q) && !isNaN(u)) {
        updated[index].total = parseFloat((q * u).toFixed(2));
      }
    }

    setLineItems(updated);
  };

  const addLineItem = () => {
    setLineItems([
      ...lineItems,
      { description: 'New item', quantity: 1, unit_price: 0, total: 0 },
    ]);
  };

  const removeLineItem = (index: number) => {
    setLineItems(lineItems.filter((_, i) => i !== index));
  };

  const handleSave = async (forceApprove = false) => {
    setIsSaving(true);
    try {
      const updatedInvoiceData: InvoiceData = {
        ...formData,
        line_items: lineItems,
      };

      const res = await saveInvoiceCorrection(invoice.id, updatedInvoiceData, forceApprove);
      setSaveSuccess(true);
      setTimeout(() => setSaveSuccess(false), 3000);

      onUpdated({
        ...invoice,
        invoice: res.invoice,
        needs_review: res.needs_review,
        human_reviewed: res.human_reviewed,
        humanized_issues: res.humanized_issues || [],
      });
    } catch (err) {
      console.error('Failed to save correction:', err);
    } finally {
      setIsSaving(false);
    }
  };

  const lineItemsSum = lineItems.reduce((acc, it) => acc + (Number(it.total) || 0), 0);
  const taxesSum =
    (Number(formData.cgst) || 0) +
    (Number(formData.sgst) || 0) +
    (Number(formData.igst) || 0);

  return (
    <aside className="w-[460px] bg-slate-900 border-l border-slate-800 flex flex-col h-full shrink-0 select-none">
      {/* Header */}
      <div className="h-11 border-b border-slate-800 px-4 flex items-center justify-between bg-slate-900/90 shrink-0">
        <div className="flex items-center gap-2">
          <FileCheck2 className="w-4 h-4 text-indigo-400" />
          <span className="text-xs font-semibold text-slate-200 uppercase tracking-wider">
            Audit & Compliance
          </span>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[11px] text-slate-400 font-mono">
            {invoice.model_used || 'gemini-flash'}
          </span>
        </div>
      </div>

      {/* Scrollable Form Body */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {/* TOP PLAIN-ENGLISH COMPLIANCE BANNER */}
        {invoice.humanized_issues && invoice.humanized_issues.length > 0 ? (
          <div className="rounded-lg bg-amber-950/30 border border-amber-800/60 p-3 space-y-3 shadow-sm">
            <div className="flex items-center gap-2 text-amber-400 text-xs font-semibold">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                {invoice.humanized_issues.length === 1
                  ? '1 Issue Requires Attention'
                  : `${invoice.humanized_issues.length} Issues Require Attention`}
              </span>
            </div>

            <div className="space-y-2">
              {invoice.humanized_issues.map((issue, idx) => (
                <div
                  key={idx}
                  className="rounded bg-slate-950/70 border border-amber-900/40 p-2.5 text-xs space-y-1"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-slate-200">{issue.title}</span>
                    <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-400 border border-amber-500/20 font-medium">
                      {issue.category.replace('_', ' ')}
                    </span>
                  </div>

                  <p className="text-slate-300 text-[11px] leading-relaxed">
                    {issue.what_is_wrong}
                  </p>

                  <div className="pt-1 text-[11px] text-amber-300/95 font-medium flex items-start gap-1">
                    <span className="text-amber-400">Action:</span>
                    <span>{issue.action_needed}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <div className="rounded-lg bg-emerald-950/30 border border-emerald-800/50 p-3 flex items-start gap-2.5 text-xs text-emerald-300 shadow-sm">
            <CheckCircle className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
            <div>
              <div className="font-semibold text-emerald-200">
                {invoice.human_reviewed ? 'Human Verified & Approved' : 'Deterministic Checks Passed (STP Approved)'}
              </div>
              <p className="text-[11px] text-emerald-300/80 mt-0.5 leading-relaxed">
                All statutory rules passed: Mod-36 GSTIN checksum verified, twin taxes reconciled, and line items match invoice totals.
              </p>
            </div>
          </div>
        )}

        {/* SECTION 1: HEADER & STATUTORY */}
        <div className="rounded-lg bg-slate-950/60 border border-slate-800 p-3 space-y-3">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
            <Building className="w-3.5 h-3.5 text-indigo-400" />
            <span>Document & Entity Details</span>
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs">
            <div className="col-span-2 space-y-1">
              <label className="text-[11px] text-slate-400 font-medium">Vendor Name</label>
              <input
                type="text"
                value={formData.vendor_name || ''}
                onChange={(e) => handleInputChange('vendor_name', e.target.value)}
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-indigo-500 font-medium"
              />
            </div>

            <div className="space-y-1">
              <label className="text-[11px] text-slate-400 font-medium">Invoice Number</label>
              <input
                type="text"
                value={formData.invoice_number || ''}
                onChange={(e) => handleInputChange('invoice_number', e.target.value)}
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1.5 font-mono text-slate-200 focus:outline-none focus:border-indigo-500"
              />
            </div>

            <div className="space-y-1">
              <label className="text-[11px] text-slate-400 font-medium">Invoice Date</label>
              <input
                type="text"
                value={formData.invoice_date || ''}
                onChange={(e) => handleInputChange('invoice_date', e.target.value)}
                placeholder="YYYY-MM-DD"
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1.5 font-mono text-slate-200 focus:outline-none focus:border-indigo-500"
              />
            </div>

            <div className="space-y-1">
              <label className="text-[11px] text-slate-400 font-medium">Vendor GSTIN</label>
              <input
                type="text"
                value={formData.vendor_gstin || ''}
                onChange={(e) => handleInputChange('vendor_gstin', e.target.value.toUpperCase())}
                placeholder="22AAAAA0000A1Z5"
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1.5 font-mono text-slate-200 focus:outline-none focus:border-indigo-500"
              />
            </div>

            <div className="space-y-1">
              <label className="text-[11px] text-slate-400 font-medium">Buyer / Customer GSTIN</label>
              <input
                type="text"
                value={formData.customer_gstin || ''}
                onChange={(e) => handleInputChange('customer_gstin', e.target.value.toUpperCase())}
                placeholder="Optional"
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1.5 font-mono text-slate-200 focus:outline-none focus:border-indigo-500"
              />
            </div>
          </div>
        </div>

        {/* SECTION 2: LINE ITEMS GRID */}
        <div className="rounded-lg bg-slate-950/60 border border-slate-800 p-3 space-y-2">
          <div className="flex items-center justify-between text-xs font-semibold text-slate-300">
            <div className="flex items-center gap-1.5">
              <Hash className="w-3.5 h-3.5 text-indigo-400" />
              <span>Extracted Line Items ({lineItems.length})</span>
            </div>
            <button
              onClick={addLineItem}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-indigo-400 hover:text-indigo-300"
            >
              <Plus className="w-3 h-3" />
              <span>Add Row</span>
            </button>
          </div>

          <div className="space-y-1.5">
            {lineItems.map((item, idx) => (
              <div
                key={idx}
                className="p-2 rounded bg-slate-900 border border-slate-800/80 space-y-1.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <input
                    type="text"
                    value={item.description}
                    onChange={(e) => handleLineItemChange(idx, 'description', e.target.value)}
                    placeholder="Item description"
                    className="w-full bg-transparent border-b border-slate-800 pb-0.5 text-slate-200 focus:outline-none focus:border-indigo-500 text-xs font-medium"
                  />
                  <button
                    onClick={() => removeLineItem(idx)}
                    className="text-slate-500 hover:text-rose-400 p-0.5"
                    title="Remove item"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label className="text-[10px] text-slate-500 block">Qty</label>
                    <input
                      type="number"
                      step="any"
                      value={item.quantity ?? ''}
                      onChange={(e) =>
                        handleLineItemChange(
                          idx,
                          'quantity',
                          e.target.value ? parseFloat(e.target.value) : null
                        )
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-0.5 text-slate-200 font-mono text-[11px]"
                    />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-500 block">Rate</label>
                    <input
                      type="number"
                      step="any"
                      value={item.unit_price ?? ''}
                      onChange={(e) =>
                        handleLineItemChange(
                          idx,
                          'unit_price',
                          e.target.value ? parseFloat(e.target.value) : null
                        )
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-0.5 text-slate-200 font-mono text-[11px]"
                    />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-500 block">Total</label>
                    <input
                      type="number"
                      step="any"
                      value={item.total ?? ''}
                      onChange={(e) =>
                        handleLineItemChange(
                          idx,
                          'total',
                          e.target.value ? parseFloat(e.target.value) : null
                        )
                      }
                      className="w-full bg-slate-950 border border-slate-800 rounded px-1.5 py-0.5 text-slate-200 font-mono text-[11px] font-semibold text-right"
                    />
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="flex justify-between items-center text-[11px] text-slate-400 px-1 pt-1 font-mono">
            <span>Sum of line items:</span>
            <span className="font-semibold text-slate-200">
              {formData.currency} {lineItemsSum.toFixed(2)}
            </span>
          </div>
        </div>

        {/* SECTION 3: FINANCIAL RECONCILIATION */}
        <div className="rounded-lg bg-slate-950/60 border border-slate-800 p-3 space-y-3">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-300">
            <DollarSign className="w-3.5 h-3.5 text-indigo-400" />
            <span>Financial Breakdown</span>
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs font-mono">
            <div>
              <label className="text-[10px] text-slate-400 block font-sans">Subtotal</label>
              <input
                type="number"
                step="any"
                value={formData.subtotal ?? ''}
                onChange={(e) =>
                  handleInputChange(
                    'subtotal',
                    e.target.value ? parseFloat(e.target.value) : null
                  )
                }
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1 text-slate-200"
              />
            </div>

            <div>
              <label className="text-[10px] text-slate-400 block font-sans">CGST</label>
              <input
                type="number"
                step="any"
                value={formData.cgst ?? ''}
                onChange={(e) =>
                  handleInputChange(
                    'cgst',
                    e.target.value ? parseFloat(e.target.value) : null
                  )
                }
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1 text-slate-200"
              />
            </div>

            <div>
              <label className="text-[10px] text-slate-400 block font-sans">SGST / UTGST</label>
              <input
                type="number"
                step="any"
                value={formData.sgst ?? ''}
                onChange={(e) =>
                  handleInputChange(
                    'sgst',
                    e.target.value ? parseFloat(e.target.value) : null
                  )
                }
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1 text-slate-200"
              />
            </div>

            <div>
              <label className="text-[10px] text-slate-400 block font-sans">IGST</label>
              <input
                type="number"
                step="any"
                value={formData.igst ?? ''}
                onChange={(e) =>
                  handleInputChange(
                    'igst',
                    e.target.value ? parseFloat(e.target.value) : null
                  )
                }
                className="w-full bg-slate-900 border border-slate-800 rounded px-2.5 py-1 text-slate-200"
              />
            </div>

            <div className="col-span-2 pt-1 border-t border-slate-800/60 flex items-center justify-between">
              <div>
                <label className="text-[11px] font-sans text-slate-400 block font-medium">
                  Grand Total ({formData.currency})
                </label>
                <span className="text-[10px] text-slate-500 font-sans">
                  Tax Sum: {taxesSum.toFixed(2)}
                </span>
              </div>
              <input
                type="number"
                step="any"
                value={formData.total ?? ''}
                onChange={(e) =>
                  handleInputChange(
                    'total',
                    e.target.value ? parseFloat(e.target.value) : null
                  )
                }
                className="w-36 text-right bg-slate-900 border border-indigo-500/50 rounded px-2.5 py-1.5 text-indigo-300 font-bold text-sm"
              />
            </div>
          </div>
        </div>
      </div>

      {/* FOOTER ACTIONS */}
      <div className="p-3 border-t border-slate-800 bg-slate-900/95 flex items-center justify-between gap-3 shrink-0">
        <button
          onClick={() => handleSave(false)}
          disabled={isSaving}
          className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-md text-xs font-medium bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition disabled:opacity-50"
        >
          {saveSuccess ? (
            <>
              <Check className="w-3.5 h-3.5 text-emerald-400" />
              <span>Saved</span>
            </>
          ) : (
            <>
              <Save className="w-3.5 h-3.5" />
              <span>Save Corrections</span>
            </>
          )}
        </button>

        <button
          onClick={() => handleSave(true)}
          disabled={isSaving}
          className="flex-1 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-md text-xs font-medium bg-emerald-600 hover:bg-emerald-500 text-white font-semibold transition shadow disabled:opacity-50"
        >
          <CheckCircle className="w-3.5 h-3.5" />
          <span>Approve Invoice</span>
        </button>
      </div>
    </aside>
  );
};

