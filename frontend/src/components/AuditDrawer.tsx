import React, { useState, useEffect } from 'react';
import type { InvoiceDetailResponse, InvoiceData, LineItem } from '../types';
import { formatMoney, formatDisplayDate } from '../utils/format';
import { saveInvoiceCorrection } from '../api/client';

interface ActivityEvent {
  icon: string;
  tone?: string;
  text: string;
  time: string;
}

interface AuditDrawerProps {
  invoice: InvoiceDetailResponse | null;
  onUpdated: (updated: InvoiceDetailResponse) => void;
  onSaveToast?: () => void;
  onSelectInvoice?: (id: string) => void;
}

export const AuditDrawer: React.FC<AuditDrawerProps> = ({
  invoice,
  onUpdated,
  onSaveToast,
  onSelectInvoice,
}) => {
  const [tab, setTab] = useState<'review' | 'activity'>('review');
  const [formData, setFormData] = useState<Partial<InvoiceData>>({});
  const [lineItems, setLineItems] = useState<LineItem[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const [commentText, setCommentText] = useState('');
  const [localActivity, setLocalActivity] = useState<ActivityEvent[]>([]);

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

      // Seed initial activity timeline
      const evs: ActivityEvent[] = [
        {
          icon: 'mail',
          text: `Received <b>${invoice.source_file || invoice.id}</b> via pipeline ingestion`,
          time: 'Today, 14:20',
        },
        {
          icon: 'spark',
          text: `Extracted structured entities by <b>${invoice.model_used || 'gemini-3.5-flash-lite'}</b>`,
          time: 'Today, 14:21',
        },
      ];
      if (invoice.humanized_issues && invoice.humanized_issues.length > 0) {
        invoice.humanized_issues.forEach((iss) => {
          evs.push({
            icon: 'warn',
            tone: 'warn',
            text: `Flagged: <b>${iss.title}</b>`,
            time: 'Today, 14:21',
          });
        });
      } else {
        evs.push({
          icon: 'check',
          tone: 'ok',
          text: 'Passed all statutory and arithmetic validation rules',
          time: 'Today, 14:21',
        });
      }
      if (invoice.human_reviewed) {
        evs.push({
          icon: 'check',
          tone: 'ok',
          text: '<b>Reviewer</b> verified and approved document',
          time: 'Just now',
        });
      }
      setLocalActivity(evs);
    }
  }, [invoice]);

  if (!invoice) {
    return (
      <aside className="panel" aria-label="Extracted data">
        <div style={{ flex: 1, display: 'grid', placeItems: 'center', color: 'var(--text-3)', fontSize: 'var(--fs-sm)' }}>
          No document selected.
        </div>
      </aside>
    );
  }

  const handleInputChange = (field: keyof InvoiceData, value: any) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
  };

  const handleLineItemChange = (index: number, field: keyof LineItem, value: any) => {
    const updated = [...lineItems];
    updated[index] = { ...updated[index], [field]: value };

    if (field === 'quantity' || field === 'unit_price') {
      const q = field === 'quantity' ? parseFloat(value) : (updated[index].quantity || 0);
      const u = field === 'unit_price' ? parseFloat(value) : (updated[index].unit_price || 0);
      if (!isNaN(q) && !isNaN(u)) {
        updated[index].total = Math.round(q * u * 100) / 100;
      }
    }
    setLineItems(updated);
  };

  const addLineItem = () => {
    setLineItems([
      ...lineItems,
      { description: '', quantity: 1, unit_price: 0, total: 0 },
    ]);
  };

  const removeLineItem = (index: number) => {
    setLineItems(lineItems.filter((_, i) => i !== index));
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      const payload: InvoiceData = {
        ...formData,
        line_items: lineItems,
      };
      const res = await saveInvoiceCorrection(invoice.id, payload);
      onUpdated({
        ...invoice,
        invoice: res.invoice,
        needs_review: res.needs_review,
        human_reviewed: res.human_reviewed,
        humanized_issues: res.humanized_issues || [],
      });
      onSaveToast?.();
    } catch (err) {
      console.error('Failed to save correction:', err);
    } finally {
      setIsSaving(false);
    }
  };

  const handleAddComment = () => {
    if (!commentText.trim()) return;
    setLocalActivity([
      ...localActivity,
      {
        icon: 'pen',
        text: `<b>Note:</b> ${commentText.trim()}`,
        time: 'Just now',
      },
    ]);
    setCommentText('');
  };

  const lineItemsSum = lineItems.reduce((acc, it) => acc + (Number(it.total) || 0), 0);
  const taxesSum =
    (Number(formData.cgst) || 0) +
    (Number(formData.sgst) || 0) +
    (Number(formData.igst) || 0);
  const printedTotal = Number(formData.total) || 0;
  const calcTotal = (formData.subtotal || lineItemsSum) + (formData.tax || taxesSum);
  const discrepancy = Math.round((printedTotal - calcTotal) * 100) / 100;

  return (
    <aside className="panel" aria-label="Extracted data">
      {/* Panel Tabs */}
      <div className="panel-tabs" role="tablist" aria-label="Panel">
        <button
          role="tab"
          aria-selected={tab === 'review'}
          onClick={() => setTab('review')}
        >
          Review
        </button>
        <button
          role="tab"
          aria-selected={tab === 'activity'}
          onClick={() => setTab('activity')}
        >
          Activity
        </button>
      </div>

      <div className="panel-scroll" id="panel">
        {tab === 'activity' ? (
          /* Activity Timeline */
          <div style={{ display: 'grid', gap: 'var(--sp-6)' }}>
            <div className="timeline">
              {localActivity.map((ev, idx) => (
                <div key={idx} className={`ev ${ev.tone || ''}`}>
                  <span className="ev-icon">
                    {ev.icon === 'mail' && (
                      <svg viewBox="0 0 16 16" aria-hidden="true">
                        <rect x="2" y="3.5" width="12" height="9" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
                        <path d="M2.5 4.5L8 8.5l5.5-4" fill="none" stroke="currentColor" strokeWidth="1.4" />
                      </svg>
                    )}
                    {ev.icon === 'spark' && (
                      <svg viewBox="0 0 16 16" aria-hidden="true">
                        <path d="M8 2l1.4 4.1L13.5 8l-4.1 1.4L8 13.5 6.6 9.4 2.5 8l4.1-1.9z" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
                      </svg>
                    )}
                    {ev.icon === 'warn' && (
                      <svg viewBox="0 0 16 16" aria-hidden="true">
                        <path d="M8 2.2l6 10.6H2z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
                        <path d="M8 6.5v3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                        <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                      </svg>
                    )}
                    {ev.icon === 'check' && (
                      <svg viewBox="0 0 16 16" aria-hidden="true">
                        <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                    {ev.icon === 'pen' && (
                      <svg viewBox="0 0 16 16" aria-hidden="true">
                        <path d="M10.5 2.5l3 3-8 8H2.5v-3z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
                      </svg>
                    )}
                  </span>
                  <div className="ev-text">
                    <span dangerouslySetInnerHTML={{ __html: ev.text }} />
                    <span className="ev-time">{ev.time}</span>
                  </div>
                </div>
              ))}
            </div>

            <div className="comment">
              <textarea
                placeholder="Add audit note or internal comment..."
                value={commentText}
                onChange={(e) => setCommentText(e.target.value)}
              />
              <div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={handleAddComment}
                >
                  Post note
                </button>
              </div>
            </div>
          </div>
        ) : (
          /* Review Tab */
          <>
            {/* 1. Mismatch / Attention Alerts */}
            {invoice.rejected ? (
              <div className="alert done" role="status" style={{ borderLeftColor: 'var(--err-fg)' }}>
                <div className="alert-head">
                  <span className="alert-icon" aria-hidden="true" style={{ color: 'var(--err-fg)' }}>
                    <svg viewBox="0 0 16 16">
                      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="1.6" />
                      <path d="M5.5 5.5l5 5M10.5 5.5l-5 5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                    </svg>
                  </span>
                  <div>
                    <div className="alert-title" style={{ color: 'var(--err-fg)' }}>Invoice Rejected</div>
                    <div className="alert-body">
                      {invoice.rejection_reason
                        ? `Reason: ${invoice.rejection_reason}`
                        : 'This invoice was flagged and marked as rejected. It is excluded from accounts payable settlement and duplicate checking.'}
                    </div>
                  </div>
                </div>
              </div>
            ) : invoice.humanized_issues && invoice.humanized_issues.length > 0 ? (
              <div style={{ display: 'grid', gap: 'var(--sp-3)' }}>
                {invoice.humanized_issues.map((iss, idx) => (
                  <div key={idx} className="alert" role="alert">
                    <div className="alert-head">
                      <span className="alert-icon" aria-hidden="true">
                        <svg viewBox="0 0 16 16">
                          <path d="M8 2.2l6 10.6H2z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
                          <path d="M8 6.5v3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                          <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                        </svg>
                      </span>
                      <div>
                        <div className="alert-title">{iss.title}</div>
                        <div className="alert-body">{iss.what_is_wrong}</div>
                      </div>
                    </div>

                    {Math.abs(discrepancy) > 0.05 && (iss.category === 'RECONCILIATION' || iss.check?.includes('sum') || iss.check?.includes('total')) && (
                      <div className="recon">
                        <div>
                          <span>Line items sum</span>
                          <b>{formatMoney(lineItemsSum, formData.currency)}</b>
                        </div>
                        {taxesSum > 0 && (
                          <div>
                            <span>Taxes</span>
                            <b>+{formatMoney(taxesSum, formData.currency)}</b>
                          </div>
                        )}
                        <div className="sum">
                          <span>Calculated total</span>
                          <b>{formatMoney(calcTotal, formData.currency)}</b>
                        </div>
                        <div className="diff">
                          <span>Discrepancy</span>
                          <b>{discrepancy > 0 ? `+${formatMoney(discrepancy, formData.currency)}` : formatMoney(discrepancy, formData.currency)}</b>
                        </div>
                      </div>
                    )}

                    <div className="alert-actions" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--sp-2)' }}>
                      <span style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-2)' }}>
                        <b>Action needed:</b> {iss.action_needed}
                      </span>
                      {iss.match_id && onSelectInvoice && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          style={{ marginLeft: 'auto', whiteSpace: 'nowrap' }}
                          onClick={() => onSelectInvoice(iss.match_id!)}
                        >
                          View original
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="alert done" role="status">
                <div className="alert-head">
                  <span className="alert-icon" aria-hidden="true">
                    <svg viewBox="0 0 16 16">
                      <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  </span>
                  <div>
                    <div className="alert-title">Deterministic Checks Passed</div>
                    <div className="alert-body">
                      {invoice.human_reviewed
                        ? 'Document verified and approved by reviewer.'
                        : 'Straight-through processed without human touch. GSTIN checksum, twin taxes, and totals reconcile.'}
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* 2. Details Properties List */}
            <section aria-labelledby="sec-details">
              <div className="sec-head">
                <h3 id="sec-details">Details</h3>
                <button
                  type="button"
                  className="link"
                  onClick={handleSave}
                  disabled={isSaving}
                  style={{ fontSize: 'var(--fs-xs)' }}
                >
                  {isSaving ? 'Saving...' : 'Save changes'}
                </button>
              </div>
              <div className="props">
                <div className="prop">
                  <label htmlFor="p-vendor">Vendor</label>
                  <div className="prop-val">
                    <input
                      id="p-vendor"
                      className="edit"
                      value={formData.vendor_name || ''}
                      onChange={(e) => handleInputChange('vendor_name', e.target.value)}
                    />
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-date">Invoice date</label>
                  <div className="prop-val" style={{ display: 'flex', flexDirection: 'column', gap: '3px' }}>
                    <input
                      id="p-date"
                      className="edit"
                      value={formData.invoice_date || ''}
                      onChange={(e) => handleInputChange('invoice_date', e.target.value)}
                      placeholder="YYYY-MM-DD"
                    />
                    {formData.invoice_date && (
                      <span style={{ fontSize: '11px', color: 'var(--text-3)' }}>
                        Formatted: <b>{formatDisplayDate(formData.invoice_date)}</b>
                      </span>
                    )}
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-num">Invoice number</label>
                  <div className="prop-val">
                    <input
                      id="p-num"
                      className="edit"
                      value={formData.invoice_number || ''}
                      onChange={(e) => handleInputChange('invoice_number', e.target.value)}
                    />
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-vgstin">Vendor GSTIN</label>
                  <div className="prop-val">
                    {formData.vendor_gstin ? (
                      <input
                        id="p-vgstin"
                        className="edit"
                        value={formData.vendor_gstin}
                        onChange={(e) => handleInputChange('vendor_gstin', e.target.value.toUpperCase())}
                      />
                    ) : (
                      <button
                        type="button"
                        className="link"
                        onClick={() => handleInputChange('vendor_gstin', '27AAAAA0000A1Z5')}
                      >
                        + Add GSTIN
                      </button>
                    )}
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-cgstin">Customer GSTIN</label>
                  <div className="prop-val">
                    <input
                      id="p-cgstin"
                      className="edit"
                      value={formData.customer_gstin || ''}
                      placeholder="Optional"
                      onChange={(e) => handleInputChange('customer_gstin', e.target.value.toUpperCase())}
                    />
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-curr">Currency</label>
                  <div className="prop-val">
                    <input
                      id="p-curr"
                      className="edit"
                      value={formData.currency || 'INR'}
                      onChange={(e) => handleInputChange('currency', e.target.value.toUpperCase())}
                    />
                  </div>
                </div>
              </div>
            </section>

            {/* 3. Line Items Table */}
            <section aria-labelledby="sec-lines">
              <div className="sec-head">
                <h3 id="sec-lines">Line items</h3>
                <span>{lineItems.length} {lineItems.length === 1 ? 'item' : 'items'}</span>
              </div>
              <table className="items" aria-label="Line items">
                <thead>
                  <tr>
                    <th>Description</th>
                    <th className="num" style={{ width: '48px' }}>Qty</th>
                    <th className="num" style={{ width: '76px' }}>Rate</th>
                    <th className="num" style={{ width: '84px' }}>Amount</th>
                    <th className="rm"></th>
                  </tr>
                </thead>
                <tbody>
                  {lineItems.map((item, idx) => (
                    <tr key={idx}>
                      <td>
                        <div className="desc-wrap">
                          <input
                            className="cell"
                            value={item.description}
                            onChange={(e) => handleLineItemChange(idx, 'description', e.target.value)}
                            placeholder="Item description"
                          />
                        </div>
                      </td>
                      <td>
                        <input
                          className="cell num"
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
                        />
                      </td>
                      <td>
                        <input
                          className="cell num"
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
                        />
                      </td>
                      <td className="amt">
                        {formatMoney(item.total, formData.currency)}
                      </td>
                      <td className="rm">
                        <button
                          type="button"
                          className="icon-btn"
                          aria-label="Remove item"
                          onClick={() => removeLineItem(idx)}
                        >
                          <svg viewBox="0 0 16 16" aria-hidden="true">
                            <path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
                          </svg>
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>

              <button
                type="button"
                className="btn btn-ghost btn-sm add-row"
                onClick={addLineItem}
              >
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <path d="M8 3.5v9M3.5 8h9" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
                Add line item
              </button>

              {/* Summary Totals */}
              <div className="summary">
                <div>
                  <span>Subtotal</span>
                  <b>{formatMoney(formData.subtotal || lineItemsSum, formData.currency)}</b>
                </div>
                {(formData.cgst || formData.sgst) ? (
                  <>
                    <div>
                      <span>CGST</span>
                      <b>+{formatMoney(formData.cgst, formData.currency)}</b>
                    </div>
                    <div>
                      <span>SGST</span>
                      <b>+{formatMoney(formData.sgst, formData.currency)}</b>
                    </div>
                  </>
                ) : formData.igst ? (
                  <div>
                    <span>IGST</span>
                    <b>+{formatMoney(formData.igst, formData.currency)}</b>
                  </div>
                ) : (
                  <div>
                    <span>Tax</span>
                    <b>+{formatMoney(formData.tax || 0, formData.currency)}</b>
                  </div>
                )}
                <div className="total">
                  <span>Total</span>
                  <div>
                    <b>{formatMoney(formData.total, formData.currency)}</b>
                  </div>
                </div>
              </div>
            </section>
          </>
        )}
      </div>
    </aside>
  );
};
