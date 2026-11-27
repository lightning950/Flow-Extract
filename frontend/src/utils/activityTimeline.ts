import type { AuditEvent, ConfidenceClearedField } from '../types';

export const SYSTEM_AUDIT_EVENTS = new Set<string>(['received', 'extracted', 'validated']);

export const ALLOWED_AUDIT_EVENT_TYPES = new Set<string>([
  'received',
  'extracted',
  'validated',
  'rejected',
  'restored',
  'approved',
  'confidence_cleared',
  'note_added',
]);

const FIELD_LABELS: Record<string, string> = {
  vendor_name: 'Vendor',
  invoice_date: 'Invoice date',
  invoice_number: 'Invoice number',
  vendor_gstin: 'Vendor GSTIN',
  customer_gstin: 'Buyer GSTIN',
  buyer_gstin: 'Buyer GSTIN',
  total: 'Total',
  subtotal: 'Subtotal',
  tax: 'Tax',
  cgst: 'CGST',
  sgst: 'SGST',
  igst: 'IGST',
  currency: 'Currency',
};

export function formatAuditFieldLabel(field: string): string {
  if (FIELD_LABELS[field]) return FIELD_LABELS[field];
  return field
    .replace(/_/g, ' ')
    .replace(/^\w/, (c) => c.toUpperCase());
}

export function filterAllowedAuditEvents(events: AuditEvent[]): AuditEvent[] {
  return events.filter((ev) => ALLOWED_AUDIT_EVENT_TYPES.has(ev.type));
}

export function getAuditActorLabel(ev: AuditEvent): string {
  if (SYSTEM_AUDIT_EVENTS.has(ev.type)) {
    return 'system';
  }
  return ev.actor || 'local user';
}

export interface FormattedConfidenceCleared {
  correctedLines: string[];
  confirmedLine: string | null;
}

export function formatConfidenceClearedPayload(payload: AuditEvent['payload']): FormattedConfidenceCleared {
  const fields = Array.isArray(payload?.fields) ? (payload.fields as ConfidenceClearedField[]) : null;

  const correctedLines: string[] = [];
  const confirmedNames: string[] = [];

  if (fields && fields.length > 0) {
    for (const f of fields) {
      const label = formatAuditFieldLabel(f.name);
      if (f.action === 'corrected') {
        const beforeVal = f.before ?? '';
        const afterVal = f.after ?? '';
        const conf = f.confidence || 'low';
        correctedLines.push(`${label} ${beforeVal} -> ${afterVal} (was ${conf} confidence)`);
      } else if (f.action === 'confirmed') {
        confirmedNames.push(label);
      }
    }
  } else {
    // Legacy payload fallback: { edited_fields, confirmed_fields }
    const edited = Array.isArray(payload?.edited_fields) ? (payload.edited_fields as string[]) : [];
    const confirmed = Array.isArray(payload?.confirmed_fields) ? (payload.confirmed_fields as string[]) : [];
    for (const name of edited) {
      correctedLines.push(`${formatAuditFieldLabel(name)} corrected (was low confidence)`);
    }
    for (const name of confirmed) {
      confirmedNames.push(formatAuditFieldLabel(name));
    }
  }

  return {
    correctedLines,
    confirmedLine: confirmedNames.length > 0 ? `Confirmed: ${confirmedNames.join(', ')}` : null,
  };
}
