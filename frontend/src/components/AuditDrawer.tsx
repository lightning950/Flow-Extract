import React, { useState, useEffect } from 'react';
import type { InvoiceDetailResponse, InvoiceData, LineItem, AuditEvent } from '../types';
import { formatMoney, formatDisplayDate, formatDateTime, formatRelativeTime } from '../utils/format';
import {
  filterAllowedAuditEvents,
  formatConfidenceClearedPayload,
  getAuditActorLabel,
} from '../utils/activityTimeline';
import { saveInvoiceCorrection, fetchInvoiceEvents, addInvoiceNote } from '../api/client';
import { AskPanel, type AskWorkspaceMeta } from './AskPanel';
import type { RightPanelTab } from '../utils/askPanel';

const CopyFilenameButton: React.FC<{ text: string }> = ({ text }) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = (e: React.MouseEvent) => {
    e.stopPropagation();
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <button
      type="button"
      className="btn-copy-filename"
      onClick={handleCopy}
      title={copied ? 'Copied to clipboard' : 'Copy full filename'}
      aria-label="Copy full filename"
    >
      {copied ? (
        <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="var(--ok-fg)" strokeWidth="2">
          <path d="M3.5 8.5l3 3 6-7" />
        </svg>
      ) : (
        <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.5">
          <rect x="5" y="5" width="8" height="8" rx="1.5" />
          <path d="M3 11V3a1 1 0 011-1h8" />
        </svg>
      )}
    </button>
  );
};

interface AuditDrawerProps {
  invoice: InvoiceDetailResponse | null;
  tab: RightPanelTab;
  onTabChange: (tab: RightPanelTab) => void;
  onUpdated: (updated: InvoiceDetailResponse) => void;
  onSaveToast?: () => void;
  onSelectInvoice?: (id: string) => void;
  onSelectDocId?: (docId: string) => void;
  askWorkspaceMeta?: AskWorkspaceMeta;
  onRequestImport?: () => void;
  onShowQueueTab?: (tab: 'REJECTED' | 'NEEDS_REVIEW') => void;
  isCollapsed?: boolean;
  onToggleCollapse?: () => void;
  onAnswerArrived?: () => void;
}

export const AuditDrawer: React.FC<AuditDrawerProps> = ({
  invoice,
  tab,
  onTabChange,
  onUpdated,
  onSaveToast,
  onSelectInvoice,
  onSelectDocId,
  askWorkspaceMeta,
  onRequestImport,
  onShowQueueTab,
  isCollapsed = false,
  onToggleCollapse,
  onAnswerArrived,
}) => {
  const [formData, setFormData] = useState<Partial<InvoiceData>>({});
  const [initialData, setInitialData] = useState<Partial<InvoiceData>>({});
  const [confirmedFields, setConfirmedFields] = useState<Set<string>>(new Set());
  const [lineItems, setLineItems] = useState<LineItem[]>([]);
  const [isSaving, setIsSaving] = useState(false);
  const [commentText, setCommentText] = useState('');
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [eventsLoading, setEventsLoading] = useState(false);
  const [eventsError, setEventsError] = useState<string | null>(null);
  const [isPostingNote, setIsPostingNote] = useState(false);
  const [noteError, setNoteError] = useState<string | null>(null);

  useEffect(() => {
    if (invoice && invoice.invoice) {
      const inv = invoice.invoice;
      const initial: Partial<InvoiceData> = {
        vendor_name: inv.vendor_name || '',
        vendor_gstin: inv.vendor_gstin || '',
        customer_gstin: inv.customer_gstin || '',
        buyer_gstin: inv.buyer_gstin || inv.customer_gstin || '',
        place_of_supply: inv.place_of_supply || '',
        gl_category: inv.gl_category || 'Other',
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
      };
      setFormData(initial);
      setInitialData(initial);
      setConfirmedFields(new Set());
      setLineItems(inv.line_items ? [...inv.line_items] : []);
    }
  }, [invoice]);

  const isFieldFlagged = (field: string) => {
    if (confirmedFields.has(field)) return false;
    const fc = invoice?.field_confidences?.find((f) => f.field === field);
    if (!fc || String(fc.confidence).toLowerCase() !== 'low') return false;
    // Editing a flagged field clears its flag immediately
    const currentVal = formData[field as keyof InvoiceData];
    const origVal = initialData[field as keyof InvoiceData];
    if (String(currentVal ?? '').trim() !== String(origVal ?? '').trim()) {
      return false;
    }
    return true;
  };

  const getFieldNote = (field: string) => {
    const note = invoice?.confidence_notes?.find((n) => n.field === field);
    if (note && note.message) return note.message;
    const fc = invoice?.field_confidences?.find((f) => f.field === field);
    return fc?.reason || 'Extracted with low confidence. Please verify with document.';
  };

  // Fetch audit events strictly from backend endpoint with race-condition prevention
  useEffect(() => {
    if (!invoice?.id) {
      setEvents([]);
      setEventsLoading(false);
      setEventsError(null);
      return;
    }

    let active = true;
    setEventsLoading(true);
    setEventsError(null);
    setEvents([]); // Immediately clear previous invoice events

    fetchInvoiceEvents(invoice.id)
      .then((data) => {
        if (active) {
          setEvents(data);
          setEventsLoading(false);
        }
      })
      .catch((err) => {
        if (active) {
          console.error('Failed to load audit events:', err);
          setEventsError('Failed to load audit history.');
          setEventsLoading(false);
        }
      });

    return () => {
      active = false;
    };
  }, [invoice?.id]);

  if (!invoice && tab !== 'ask') {
    return (
      <aside className="panel" aria-label="Extracted data">
        <div className="panel-tabs" role="tablist" aria-label="Panel">
          <button role="tab" aria-selected={false} onClick={() => onTabChange('review')}>Review</button>
          <button role="tab" aria-selected={false} onClick={() => onTabChange('activity')}>Activity</button>
          <button role="tab" aria-selected={false} onClick={() => onTabChange('ask')}>Ask</button>
        </div>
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
    if (!invoice) return;
    setIsSaving(true);
    try {
      const payload: InvoiceData = {
        ...formData,
        line_items: lineItems,
      };
      const res = await saveInvoiceCorrection(invoice.id, payload, false, Array.from(confirmedFields));
      onUpdated({
        ...invoice,
        invoice: res.invoice,
        needs_review: res.needs_review,
        human_reviewed: res.human_reviewed,
        humanized_issues: res.humanized_issues || [],
        field_confidences: res.field_confidences || invoice.field_confidences,
        confidence_notes: res.confidence_notes || [],
      });
      onSaveToast?.();
    } catch (err) {
      console.error('Failed to save correction:', err);
    } finally {
      setIsSaving(false);
    }
  };

  const handleAddComment = async () => {
    if (!commentText.trim() || !invoice?.id || isPostingNote) return;
    const text = commentText.trim();
    if (text.length > 2000) {
      setNoteError('Note text cannot exceed 2000 characters.');
      return;
    }
    setIsPostingNote(true);
    setNoteError(null);
    try {
      const newEvent = await addInvoiceNote(invoice.id, text);
      setEvents((prev) => [...prev, newEvent]);
      setCommentText('');
    } catch (err: any) {
      console.error('Failed to post audit note:', err);
      setNoteError(err?.response?.data?.detail || 'Failed to post audit note.');
    } finally {
      setIsPostingNote(false);
    }
  };

  const renderEventDetails = (ev: AuditEvent) => {
    const timeStr = formatDateTime(ev.ts);
    const relStr = formatRelativeTime(ev.ts);
    const fileName = ev.payload.source_file || invoice?.source_file || ev.invoice_id;

    switch (ev.type) {
      case 'received':
        return {
          icon: 'mail',
          tone: '',
          content: (
            <span>
              Received <strong>{fileName}</strong>
              <CopyFilenameButton text={fileName} /> via pipeline ingestion
            </span>
          ),
          time: timeStr,
          relativeTime: relStr,
        };

      case 'extracted':
        return {
          icon: 'spark',
          tone: '',
          content: (
            <span>
              Extracted structured entities by <strong>{ev.payload.model_used || 'Gemini model'}</strong>
              {ev.payload.fallbacks_tried ? (
                <span style={{ color: 'var(--text-3)', fontSize: 'var(--fs-xs)' }}>
                  {' '}({ev.payload.fallbacks_tried} fallback attempts)
                </span>
              ) : null}
            </span>
          ),
          time: timeStr,
          relativeTime: relStr,
        };

      case 'validated': {
        const rules = ev.payload.rules;
        if (!rules || rules.length === 0) {
          return {
            icon: 'check',
            tone: '',
            content: (
              <span style={{ color: 'var(--text-3)' }}>
                Validation details weren't recorded for this invoice.
              </span>
            ),
            time: timeStr,
            relativeTime: relStr,
          };
        }
        const failures = rules.filter((r) => !r.passed);
        if (failures.length === 0) {
          return {
            icon: 'check',
            tone: 'ok',
            content: (
              <span>
                Passed all statutory and arithmetic validation rules ({rules.length} checks)
              </span>
            ),
            time: timeStr,
            relativeTime: relStr,
          };
        }
        return {
          icon: 'warn',
          tone: 'warn',
          content: (
            <div>
              <div><strong>Validation flagged {failures.length} {failures.length === 1 ? 'issue' : 'issues'}:</strong></div>
              <ul style={{ margin: '4px 0 0 0', paddingLeft: '18px', fontSize: 'var(--fs-xs)', color: 'var(--text-2)' }}>
                {failures.map((f, idx) => (
                  <li key={idx} style={{ marginTop: '2px' }}>
                    <strong>{f.rule_id}:</strong> {f.message}
                  </li>
                ))}
              </ul>
            </div>
          ),
          time: timeStr,
          relativeTime: relStr,
        };
      }

      case 'rejected':
        return {
          icon: 'err',
          tone: 'err',
          content: (
            <span>
              <strong>Rejected:</strong> {ev.payload.reason ? ev.payload.reason : 'No reason specified'}
            </span>
          ),
          time: timeStr,
          relativeTime: relStr,
        };

      case 'restored':
        return {
          icon: 'check',
          tone: '',
          content: (
            <span>Restored to active review queue from rejected state</span>
          ),
          time: timeStr,
          relativeTime: relStr,
        };

      case 'approved':
        return {
          icon: 'check',
          tone: 'ok',
          content: (
            <span>
              <strong>Reviewer</strong> verified and approved document
            </span>
          ),
          time: timeStr,
          relativeTime: relStr,
        };

      case 'confidence_cleared': {
        const { correctedLines, confirmedLine } = formatConfidenceClearedPayload(ev.payload);
        return {
          icon: 'check',
          tone: 'ok',
          content: (
            <div style={{ display: 'grid', gap: '2px', overflowWrap: 'anywhere', wordBreak: 'break-word' }}>
              {correctedLines.map((line, i) => (
                <div key={i}>{line}</div>
              ))}
              {confirmedLine && <div>{confirmedLine}</div>}
              {correctedLines.length === 0 && !confirmedLine && (
                <div>Cleared low-confidence flags</div>
              )}
            </div>
          ),
          time: timeStr,
          relativeTime: relStr,
        };
      }

      case 'note_added':
        return {
          icon: 'pen',
          tone: 'note',
          content: (
            <div>
              <div style={{ fontWeight: 600, marginBottom: '2px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                <span>Audit Note</span>
                <span style={{ fontSize: 'var(--fs-xs)', color: 'var(--text-3)', fontWeight: 'normal' }}>
                  ({ev.actor})
                </span>
              </div>
              <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', color: 'var(--text)' }}>
                {ev.payload.text}
              </div>
            </div>
          ),
          time: timeStr,
          relativeTime: relStr,
        };

      default:
        return null;
    }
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
    <aside id="right-audit-panel" className="panel" aria-label="Extracted data">
      {/* Panel Tabs */}
      <div className="panel-tabs" role="tablist" aria-label="Panel">
        <button
          role="tab"
          aria-selected={tab === 'review'}
          onClick={() => onTabChange('review')}
        >
          Review
        </button>
        <button
          role="tab"
          aria-selected={tab === 'activity'}
          onClick={() => onTabChange('activity')}
        >
          Activity
        </button>
        <button
          role="tab"
          aria-selected={tab === 'ask'}
          onClick={() => onTabChange('ask')}
        >
          Ask
        </button>
        {onToggleCollapse && (
          <button
            type="button"
            className="icon-btn panel-collapse-btn right-panel-collapse-btn"
            onClick={onToggleCollapse}
            aria-expanded={!isCollapsed}
            aria-controls="right-audit-panel"
            aria-label="Collapse right panel"
            title="Collapse panel (Ctrl/Cmd+Alt+B)"
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path d="M6 3.5L10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        )}
      </div>

      {/* Ask tab stays mounted across tab switches and invoice changes so conversation & scroll persist */}
      <AskPanel
        isActive={tab === 'ask'}
        onSelectDocId={(docId) => onSelectDocId?.(docId)}
        focusDocId={invoice?.document_id ?? null}
        workspaceMeta={askWorkspaceMeta}
        onRequestImport={onRequestImport}
        onShowQueueTab={onShowQueueTab}
        onAnswerArrived={onAnswerArrived}
      />

      <div className="panel-scroll" id="panel" hidden={tab === 'ask'}>
        {tab === 'activity' ? (
          /* Activity Timeline */
          <div style={{ display: 'grid', gap: 'var(--sp-6)' }}>
            {eventsLoading ? (
              <div style={{ padding: 'var(--sp-5)', color: 'var(--text-3)', fontSize: 'var(--fs-sm)', textAlign: 'center' }}>
                Loading audit history...
              </div>
            ) : eventsError ? (
              <div style={{ padding: 'var(--sp-4)', color: 'var(--err-fg)', fontSize: 'var(--fs-sm)', textAlign: 'center' }}>
                {eventsError}
              </div>
            ) : events.length === 0 ? (
              <div style={{ padding: 'var(--sp-4)', color: 'var(--text-3)', fontSize: 'var(--fs-sm)', textAlign: 'center' }}>
                No recorded audit activity for this invoice.
              </div>
            ) : (
              <div className="timeline">
                {filterAllowedAuditEvents(events).map((ev) => {
                  const details = renderEventDetails(ev);
                  if (!details) return null;
                  const actorLabel = getAuditActorLabel(ev);
                  return (
                    <div key={ev.id} className={`ev ${details.tone || ''}`}>
                      <span className="ev-icon">
                        {details.icon === 'mail' && (
                          <svg viewBox="0 0 16 16" aria-hidden="true">
                            <rect x="2" y="3.5" width="12" height="9" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
                            <path d="M2.5 4.5L8 8.5l5.5-4" fill="none" stroke="currentColor" strokeWidth="1.4" />
                          </svg>
                        )}
                        {details.icon === 'spark' && (
                          <svg viewBox="0 0 16 16" aria-hidden="true">
                            <path d="M8 2l1.4 4.1L13.5 8l-4.1 1.4L8 13.5 6.6 9.4 2.5 8l4.1-1.9z" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
                          </svg>
                        )}
                        {details.icon === 'warn' && (
                          <svg viewBox="0 0 16 16" aria-hidden="true">
                            <path d="M8 2.2l6 10.6H2z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
                            <path d="M8 6.5v3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                            <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                          </svg>
                        )}
                        {details.icon === 'check' && (
                          <svg viewBox="0 0 16 16" aria-hidden="true">
                            <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
                          </svg>
                        )}
                        {details.icon === 'pen' && (
                          <svg viewBox="0 0 16 16" aria-hidden="true">
                            <path d="M10.5 2.5l3 3-8 8H2.5v-3z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
                          </svg>
                        )}
                        {details.icon === 'err' && (
                          <svg viewBox="0 0 16 16" aria-hidden="true">
                            <circle cx="8" cy="8" r="6.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                            <path d="M5.5 5.5l5 5M10.5 5.5l-5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                          </svg>
                        )}
                      </span>
                      <div className="ev-text">
                        <div>{details.content}</div>
                        <span className="ev-time" title={details.relativeTime || undefined}>
                          {details.time} · {actorLabel}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="comment">
              <textarea
                placeholder="Add audit note or internal comment..."
                value={commentText}
                onChange={(e) => {
                  setCommentText(e.target.value);
                  if (noteError) setNoteError(null);
                }}
                disabled={isPostingNote}
                maxLength={2000}
              />
              {noteError && (
                <div style={{ color: 'var(--err-fg)', fontSize: 'var(--fs-xs)', marginTop: '-4px' }}>
                  {noteError}
                </div>
              )}
              <div className="comment-actions">
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={handleAddComment}
                  disabled={isPostingNote || !commentText.trim()}
                >
                  {isPostingNote ? 'Posting...' : 'Post note'}
                </button>
              </div>
            </div>
          </div>
        ) : invoice ? (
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

            {/* Confidence Warning Alerts */}
            {invoice.confidence_notes && invoice.confidence_notes.length > 0 && !invoice.human_reviewed && (
              <div style={{ display: 'grid', gap: 'var(--sp-2)' }}>
                {invoice.confidence_notes.map((cn, idx) => (
                  <div key={idx} className="alert alert-warn" role="alert">
                    <div className="alert-head">
                      <span className="alert-icon" aria-hidden="true" style={{ color: 'var(--warn-fg)' }}>
                        <svg viewBox="0 0 16 16">
                          <path d="M8 2.2l6 10.6H2z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
                          <path d="M8 6.5v3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                          <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                        </svg>
                      </span>
                      <div>
                        <div className="alert-title" style={{ color: 'var(--warn-fg)' }}>{cn.title}</div>
                        <div className="alert-body">{cn.message}</div>
                      </div>
                    </div>
                  </div>
                ))}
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
                      className={`edit ${isFieldFlagged('vendor_name') ? 'field-warn' : ''}`}
                      aria-describedby={isFieldFlagged('vendor_name') ? 'warn-vendor_name' : undefined}
                      value={formData.vendor_name || ''}
                      onChange={(e) => handleInputChange('vendor_name', e.target.value)}
                    />
                    {isFieldFlagged('vendor_name') && (
                      <div id="warn-vendor_name" className="field-warn-card" role="status">
                        <div className="field-warn-header">
                          <span className="field-warn-tag">
                            <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                              <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                              <path d="M8 6.5v3" strokeLinecap="round" />
                              <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                            </svg>
                            Low confidence
                          </span>
                          <button
                            type="button"
                            className="btn-confirm-field"
                            onClick={() => setConfirmedFields((prev) => new Set(prev).add('vendor_name'))}
                            title="Confirm value is correct"
                          >
                            ✓ Confirm
                          </button>
                        </div>
                        <p className="field-warn-desc">{getFieldNote('vendor_name')}</p>
                      </div>
                    )}
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-date">Invoice date</label>
                  <div className="prop-val" style={{ display: 'flex', flexDirection: 'column', gap: '3px' }}>
                    <input
                      id="p-date"
                      className={`edit ${isFieldFlagged('invoice_date') ? 'field-warn' : ''}`}
                      aria-describedby={isFieldFlagged('invoice_date') ? 'warn-invoice_date' : undefined}
                      value={formData.invoice_date || ''}
                      onChange={(e) => handleInputChange('invoice_date', e.target.value)}
                      placeholder="YYYY-MM-DD"
                    />
                    {isFieldFlagged('invoice_date') && (
                      <div id="warn-invoice_date" className="field-warn-card" role="status">
                        <div className="field-warn-header">
                          <span className="field-warn-tag">
                            <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                              <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                              <path d="M8 6.5v3" strokeLinecap="round" />
                              <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                            </svg>
                            Low confidence
                          </span>
                          <button
                            type="button"
                            className="btn-confirm-field"
                            onClick={() => setConfirmedFields((prev) => new Set(prev).add('invoice_date'))}
                            title="Confirm value is correct"
                          >
                            ✓ Confirm
                          </button>
                        </div>
                        <p className="field-warn-desc">{getFieldNote('invoice_date')}</p>
                      </div>
                    )}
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
                      className={`edit ${isFieldFlagged('invoice_number') ? 'field-warn' : ''}`}
                      aria-describedby={isFieldFlagged('invoice_number') ? 'warn-invoice_number' : undefined}
                      value={formData.invoice_number || ''}
                      onChange={(e) => handleInputChange('invoice_number', e.target.value)}
                    />
                    {isFieldFlagged('invoice_number') && (
                      <div id="warn-invoice_number" className="field-warn-card" role="status">
                        <div className="field-warn-header">
                          <span className="field-warn-tag">
                            <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                              <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                              <path d="M8 6.5v3" strokeLinecap="round" />
                              <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                            </svg>
                            Low confidence
                          </span>
                          <button
                            type="button"
                            className="btn-confirm-field"
                            onClick={() => setConfirmedFields((prev) => new Set(prev).add('invoice_number'))}
                            title="Confirm value is correct"
                          >
                            ✓ Confirm
                          </button>
                        </div>
                        <p className="field-warn-desc">{getFieldNote('invoice_number')}</p>
                      </div>
                    )}
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-vgstin">Vendor GSTIN</label>
                  <div className="prop-val">
                    {formData.vendor_gstin ? (
                      <input
                        id="p-vgstin"
                        className={`edit ${isFieldFlagged('vendor_gstin') ? 'field-warn' : ''}`}
                        aria-describedby={isFieldFlagged('vendor_gstin') ? 'warn-vendor_gstin' : undefined}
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
                    {isFieldFlagged('vendor_gstin') && (
                      <div id="warn-vendor_gstin" className="field-warn-card" role="status">
                        <div className="field-warn-header">
                          <span className="field-warn-tag">
                            <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                              <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                              <path d="M8 6.5v3" strokeLinecap="round" />
                              <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                            </svg>
                            Low confidence
                          </span>
                          <button
                            type="button"
                            className="btn-confirm-field"
                            onClick={() => setConfirmedFields((prev) => new Set(prev).add('vendor_gstin'))}
                            title="Confirm value is correct"
                          >
                            ✓ Confirm
                          </button>
                        </div>
                        <p className="field-warn-desc">{getFieldNote('vendor_gstin')}</p>
                      </div>
                    )}
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-cgstin">Buyer GSTIN</label>
                  <div className="prop-val">
                    <input
                      id="p-cgstin"
                      className={`edit ${isFieldFlagged('customer_gstin') ? 'field-warn' : ''}`}
                      aria-describedby={isFieldFlagged('customer_gstin') ? 'warn-customer_gstin' : undefined}
                      value={formData.buyer_gstin || formData.customer_gstin || ''}
                      placeholder="Optional (15-digit GSTIN)"
                      onChange={(e) => {
                        const val = e.target.value.toUpperCase();
                        handleInputChange('buyer_gstin', val);
                        handleInputChange('customer_gstin', val);
                      }}
                    />
                    {isFieldFlagged('customer_gstin') && (
                      <div id="warn-customer_gstin" className="field-warn-card" role="status">
                        <div className="field-warn-header">
                          <span className="field-warn-tag">
                            <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                              <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                              <path d="M8 6.5v3" strokeLinecap="round" />
                              <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                            </svg>
                            Low confidence
                          </span>
                          <button
                            type="button"
                            className="btn-confirm-field"
                            onClick={() => setConfirmedFields((prev) => new Set(prev).add('customer_gstin'))}
                            title="Confirm value is correct"
                          >
                            ✓ Confirm
                          </button>
                        </div>
                        <p className="field-warn-desc">{getFieldNote('customer_gstin')}</p>
                      </div>
                    )}
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-pos">Place of Supply</label>
                  <div className="prop-val">
                    <input
                      id="p-pos"
                      className="edit"
                      value={formData.place_of_supply || ''}
                      placeholder="e.g. 27-Maharashtra"
                      onChange={(e) => handleInputChange('place_of_supply', e.target.value)}
                    />
                  </div>
                </div>

                <div className="prop">
                  <label htmlFor="p-gl-cat">GL Category</label>
                  <div className="prop-val">
                    <select
                      id="p-gl-cat"
                      className="edit"
                      value={formData.gl_category || 'Other'}
                      onChange={(e) => handleInputChange('gl_category', e.target.value)}
                    >
                      {[
                        'IT Hardware',
                        'Software & SaaS',
                        'Telecom & Internet',
                        'Travel & Lodging',
                        'Food & Dining',
                        'Insurance & Finance',
                        'Utilities',
                        'Other',
                      ].map((cat) => (
                        <option key={cat} value={cat}>
                          {cat}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {invoice?.gst_check && (
                  <div className="prop">
                    <label>GST Check</label>
                    <div className="prop-val">
                      <span
                        className={`gst-check-badge ${
                          invoice.gst_check.includes('Mismatch')
                            ? 'err'
                            : invoice.gst_check.includes('Missing')
                            ? 'warn'
                            : 'ok'
                        }`}
                      >
                        <span className="gst-check-dot" aria-hidden="true" />
                        <span>{invoice.gst_check}</span>
                      </span>
                    </div>
                  </div>
                )}

                <div className="prop">
                  <label htmlFor="p-curr">Currency</label>
                  <div className="prop-val">
                    <input
                      id="p-curr"
                      className={`edit ${isFieldFlagged('currency') ? 'field-warn' : ''}`}
                      aria-describedby={isFieldFlagged('currency') ? 'warn-currency' : undefined}
                      value={formData.currency || 'INR'}
                      onChange={(e) => handleInputChange('currency', e.target.value.toUpperCase())}
                    />
                    {isFieldFlagged('currency') && (
                      <div id="warn-currency" className="field-warn-card" role="status">
                        <div className="field-warn-header">
                          <span className="field-warn-tag">
                            <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                              <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                              <path d="M8 6.5v3" strokeLinecap="round" />
                              <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
                            </svg>
                            Low confidence
                          </span>
                          <button
                            type="button"
                            className="btn-confirm-field"
                            onClick={() => setConfirmedFields((prev) => new Set(prev).add('currency'))}
                            title="Confirm value is correct"
                          >
                            ✓ Confirm
                          </button>
                        </div>
                        <p className="field-warn-desc">{getFieldNote('currency')}</p>
                      </div>
                    )}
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
        ) : null}
      </div>
    </aside>
  );
};
