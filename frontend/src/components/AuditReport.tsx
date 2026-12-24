import React from 'react';
import { formatMoney } from '../utils/format';

interface AuditReportProps {
  report: Record<string, any>;
  onSelectDocId: (docId: string) => void;
}

export const DEFAULT_AUDIT_SECTION_OPEN = {
  findings: true,
  vendors: false,
  monthly: false,
  gst: false,
  fees: false,
  anomalies: false,
  notDeterminable: false,
} as const;

function escapeCsvCell(val: unknown): string {
  const s = String(val ?? '');
  if (/[",\n]/.test(s)) {
    return `"${s.replace(/"/g, '""')}"`;
  }
  return s;
}

export function buildAuditCsv(report: Record<string, any>): string {
  const lines: string[] = [];
  const pushRow = (cells: unknown[]) => lines.push(cells.map(escapeCsvCell).join(','));

  const scope = report.scope || {};
  pushRow(['Section', 'Item', 'Doc IDs', 'Invoice Numbers', 'Count', 'Amount', 'Details']);
  pushRow([
    'Scope',
    'Included / Total',
    (scope.included_doc_ids || []).join('; '),
    '',
    `${scope.included_count ?? 0}/${scope.total_count ?? 0}`,
    scope.total_spend ?? '',
    `Excluded: ${scope.excluded_count ?? 0}; Missing IDs: ${(scope.missing_doc_ids || []).join('; ') || 'none'}`,
  ]);

  for (const v of report.vendors || []) {
    pushRow([
      'Vendors',
      v.gstin,
      (v.doc_ids || []).join('; '),
      (v.invoice_numbers || []).join('; '),
      v.count,
      v.total,
      (v.name_spellings || []).join(' | '),
    ]);
  }

  for (const m of report.monthly || []) {
    pushRow(['Monthly', m.month, (m.doc_ids || []).join('; '), '', m.count, m.total, '']);
  }

  for (const g of report.gst?.documents || []) {
    pushRow([
      'GST',
      g.vendor,
      g.document_id,
      g.invoice_number,
      1,
      g.tax_total,
      `${g.tax_type} | CGST:${g.cgst} SGST:${g.sgst} IGST:${g.igst} | Rate:${g.effective_rate ?? ''}%`,
    ]);
  }

  for (const a of report.anomalies || []) {
    pushRow([
      'Anomalies',
      a.rule,
      (a.doc_ids || []).join('; '),
      '',
      (a.doc_ids || []).length,
      '',
      `${a.status}: ${a.reason}`,
    ]);
  }

  for (const mf of report.not_determinable?.missing_fields_per_doc || []) {
    pushRow([
      'Not Determinable',
      'Missing fields',
      mf.document_id,
      mf.invoice_number,
      (mf.missing || []).length,
      '',
      (mf.missing || []).join('; '),
    ]);
  }

  return lines.join('\n');
}

export const AuditReport: React.FC<AuditReportProps> = ({ report, onSelectDocId }) => {
  const scope = report.scope || {};
  const vendors: any[] = report.vendors || [];
  const monthly: any[] = report.monthly || [];
  const gstDocs: any[] = report.gst?.documents || [];
  const gstByRate: any[] = report.gst?.totals_by_effective_rate || [];
  const igstDocIds: string[] = report.gst?.igst_doc_ids || [];
  const fees = report.marketplace_fees || {};
  const anomalies: any[] = report.anomalies || [];
  const notDet = report.not_determinable || {};

  // Build invoice_number lookup by doc_id from gstDocs so every row shows Doc ID + invoice number
  const invNumByDocId = new Map<string, string>();
  for (const g of gstDocs) {
    if (g.document_id) invNumByDocId.set(g.document_id, g.invoice_number || '');
  }

  const findingAnomalies = anomalies.filter((a) => a.status === 'findings');
  const flaggedRows: Array<{ docId: string; invNum: string; reason: string }> = [];
  for (const a of findingAnomalies) {
    for (const did of a.doc_ids || []) {
      flaggedRows.push({
        docId: did,
        invNum: invNumByDocId.get(did) || '',
        reason: a.reason,
      });
    }
  }

  const handleExportAudit = () => {
    const csv = buildAuditCsv(report);
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'ap_audit_report.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  };

  return (
    <div className="audit-report">
      <div className="audit-report-head">
        <span className="audit-report-meta">
          {scope.included_count ?? 0} of {scope.total_count ?? 0} invoices · {formatMoney(scope.total_spend ?? 0, 'INR')}
          {scope.missing_doc_ids?.length > 0 ? ` · Gap: ${scope.missing_doc_ids.join(', ')}` : ''}
        </span>
        <button type="button" className="btn btn-secondary btn-sm" onClick={handleExportAudit}>
          Export audit
        </button>
      </div>

      {/* Findings Summary (open by default) */}
      <details className="audit-section" open={DEFAULT_AUDIT_SECTION_OPEN.findings}>
        <summary className="audit-section-summary">
          <span>Findings</span>
          <span className="audit-section-hint">
            {findingAnomalies.length} rule(s) flagged · {(report.anomaly_doc_ids || []).length} doc(s)
          </span>
        </summary>
        <div className="audit-section-body">
          {scope.missing_doc_ids?.length > 0 && (
            <p className="audit-gap-note">
              Missing in {scope.doc_id_range || 'sequence'}: {scope.missing_doc_ids.join(', ')}
              {scope.excluded_count ? ` (${scope.excluded_count} excluded)` : ''}
            </p>
          )}
          {flaggedRows.length === 0 ? (
            <p className="audit-empty-note">All {anomalies.length} anomaly rules cleared with zero findings.</p>
          ) : (
            <ul className="audit-findings-list">
              {flaggedRows.map((item, idx) => (
                <li key={`${item.docId}-${idx}`}>
                  <button
                    type="button"
                    className="chat-doc-link"
                    onClick={() => onSelectDocId(item.docId)}
                  >
                    {item.docId}
                  </button>
                  {item.invNum && <span className="audit-inv-num">#{item.invNum}</span>}
                  <span className="audit-finding-reason">{item.reason}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </details>

      {/* Vendors */}
      <details className="audit-section" open={DEFAULT_AUDIT_SECTION_OPEN.vendors}>
        <summary className="audit-section-summary">
          <span>Vendors</span>
          <span className="audit-section-hint">{vendors.length} GSTIN group(s)</span>
        </summary>
        <div className="audit-table-wrap">
          <table className="audit-table">
            <thead>
              <tr>
                <th>GSTIN</th>
                <th>Spellings</th>
                <th>Doc IDs / Invoice #</th>
                <th className="num">Docs</th>
                <th className="num">Total</th>
              </tr>
            </thead>
            <tbody>
              {vendors.map((v) => (
                <tr key={v.gstin}>
                  <td>{v.gstin}{v.gstin_valid === false ? ' (invalid)' : ''}</td>
                  <td title={(v.name_spellings || []).join(', ')}>{(v.name_spellings || []).join(' / ')}</td>
                  <td>
                    {(v.doc_ids || []).map((did: string, i: number) => (
                      <span key={did} className="audit-doc-pair">
                        <button type="button" className="chat-doc-link" onClick={() => onSelectDocId(did)}>
                          {did}
                        </button>
                        {v.invoice_numbers?.[i] ? ` (#${v.invoice_numbers[i]})` : ''}
                        {i < v.doc_ids.length - 1 ? ', ' : ''}
                      </span>
                    ))}
                  </td>
                  <td className="num">{v.count}</td>
                  <td className="num">{formatMoney(v.total, v.currency)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>

      {/* Monthly spend */}
      <details className="audit-section" open={DEFAULT_AUDIT_SECTION_OPEN.monthly}>
        <summary className="audit-section-summary">
          <span>Monthly spend</span>
          <span className="audit-section-hint">{monthly.length} month(s)</span>
        </summary>
        <div className="audit-table-wrap">
          <table className="audit-table">
            <thead>
              <tr>
                <th>Month</th>
                <th className="num">Docs</th>
                <th className="num">Total</th>
                <th>Doc IDs / Invoice #</th>
              </tr>
            </thead>
            <tbody>
              {monthly.map((m) => (
                <tr key={m.month}>
                  <td>{m.month}</td>
                  <td className="num">{m.count}</td>
                  <td className="num">{formatMoney(m.total, 'INR')}</td>
                  <td>
                    {(m.doc_ids || []).length === 0
                      ? '—'
                      : (m.doc_ids || []).map((did: string, i: number) => (
                          <span key={did} className="audit-doc-pair">
                            <button type="button" className="chat-doc-link" onClick={() => onSelectDocId(did)}>
                              {did}
                            </button>
                            {invNumByDocId.get(did) ? ` (#${invNumByDocId.get(did)})` : ''}
                            {i < m.doc_ids.length - 1 ? ', ' : ''}
                          </span>
                        ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>

      {/* GST */}
      <details className="audit-section" open={DEFAULT_AUDIT_SECTION_OPEN.gst}>
        <summary className="audit-section-summary">
          <span>GST</span>
          <span className="audit-section-hint">
            {gstByRate.map((r) => `${r.effective_rate} (${r.count})`).join(', ')} · IGST: {igstDocIds.length}
          </span>
        </summary>
        <div className="audit-table-wrap">
          <table className="audit-table">
            <thead>
              <tr>
                <th>Doc ID</th>
                <th>Invoice #</th>
                <th>Vendor</th>
                <th>Type</th>
                <th className="num">CGST</th>
                <th className="num">SGST</th>
                <th className="num">IGST</th>
                <th className="num">Tax</th>
                <th className="num">Rate</th>
              </tr>
            </thead>
            <tbody>
              {gstDocs.map((g) => (
                <tr key={g.document_id}>
                  <td>
                    <button type="button" className="chat-doc-link" onClick={() => onSelectDocId(g.document_id)}>
                      {g.document_id}
                    </button>
                  </td>
                  <td>{g.invoice_number}</td>
                  <td>{g.vendor}</td>
                  <td>{g.tax_type}</td>
                  <td className="num">{formatMoney(g.cgst, g.currency)}</td>
                  <td className="num">{formatMoney(g.sgst, g.currency)}</td>
                  <td className="num">{formatMoney(g.igst, g.currency)}</td>
                  <td className="num">{formatMoney(g.tax_total, g.currency)}</td>
                  <td className="num">{g.effective_rate !== null ? `${g.effective_rate}%` : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>

      {/* Fees scan */}
      <details className="audit-section" open={DEFAULT_AUDIT_SECTION_OPEN.fees}>
        <summary className="audit-section-summary">
          <span>Fees scan</span>
          <span className="audit-section-hint">{fees.summary || '0 line items matched'}</span>
        </summary>
        <div className="audit-section-body">
          {(fees.line_item_matches || []).length === 0 ? (
            <p className="audit-empty-note">{fees.summary || '0 line items matched'}.</p>
          ) : (
            <div className="audit-table-wrap">
              <table className="audit-table">
                <thead>
                  <tr>
                    <th>Doc ID</th>
                    <th>Invoice #</th>
                    <th>Description</th>
                    <th>Keyword</th>
                    <th className="num">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {fees.line_item_matches.map((f: any, idx: number) => (
                    <tr key={`${f.document_id}-${idx}`}>
                      <td>
                        <button type="button" className="chat-doc-link" onClick={() => onSelectDocId(f.document_id)}>
                          {f.document_id}
                        </button>
                      </td>
                      <td>{f.invoice_number}</td>
                      <td>{f.description}</td>
                      <td>{f.matched_keyword}</td>
                      <td className="num">{formatMoney(f.total, 'INR')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </details>

      {/* Anomaly rules */}
      <details className="audit-section" open={DEFAULT_AUDIT_SECTION_OPEN.anomalies}>
        <summary className="audit-section-summary">
          <span>Anomaly rules</span>
          <span className="audit-section-hint">{findingAnomalies.length} of {anomalies.length} flagged</span>
        </summary>
        <div className="audit-table-wrap">
          <table className="audit-table">
            <thead>
              <tr>
                <th>Rule</th>
                <th>Status</th>
                <th>Doc IDs / Invoice #</th>
                <th>Reason</th>
              </tr>
            </thead>
            <tbody>
              {anomalies.map((a) => (
                <tr key={a.rule}>
                  <td>{a.rule}</td>
                  <td>{a.status}</td>
                  <td>
                    {(a.doc_ids || []).length === 0
                      ? '—'
                      : (a.doc_ids || []).map((did: string, i: number) => (
                          <span key={did} className="audit-doc-pair">
                            <button type="button" className="chat-doc-link" onClick={() => onSelectDocId(did)}>
                              {did}
                            </button>
                            {invNumByDocId.get(did) ? ` (#${invNumByDocId.get(did)})` : ''}
                            {i < a.doc_ids.length - 1 ? ', ' : ''}
                          </span>
                        ))}
                  </td>
                  <td>{a.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>

      {/* Not determinable */}
      <details className="audit-section" open={DEFAULT_AUDIT_SECTION_OPEN.notDeterminable}>
        <summary className="audit-section-summary">
          <span>Not determinable</span>
          <span className="audit-section-hint">
            {(notDet.missing_fields_per_doc || []).length} doc(s) missing fields · {(notDet.schema_lacks || []).length} schema gaps
          </span>
        </summary>
        <div className="audit-section-body">
          {(notDet.missing_fields_per_doc || []).length > 0 && (
            <div className="audit-table-wrap">
              <table className="audit-table">
                <thead>
                  <tr>
                    <th>Doc ID</th>
                    <th>Invoice #</th>
                    <th>Missing fields</th>
                  </tr>
                </thead>
                <tbody>
                  {notDet.missing_fields_per_doc.map((m: any) => (
                    <tr key={m.document_id}>
                      <td>
                        <button type="button" className="chat-doc-link" onClick={() => onSelectDocId(m.document_id)}>
                          {m.document_id}
                        </button>
                      </td>
                      <td>{m.invoice_number}</td>
                      <td>{(m.missing || []).join(', ')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {(notDet.raw_text_present_not_extracted || []).length > 0 && (
            <p className="audit-gap-note">
              In raw text only:{' '}
              {notDet.raw_text_present_not_extracted
                .map((r: any) => `${r.field} (${(r.doc_ids || []).join(', ')})`)
                .join(' · ')}
            </p>
          )}
          {(notDet.schema_lacks || []).length > 0 && (
            <p className="audit-gap-note">Schema lacks: {(notDet.schema_lacks || []).join(', ')}</p>
          )}
        </div>
      </details>
    </div>
  );
};
