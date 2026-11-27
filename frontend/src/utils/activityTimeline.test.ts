import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  filterAllowedAuditEvents,
  formatConfidenceClearedPayload,
  getAuditActorLabel,
} from './activityTimeline.ts';
import type { AuditEvent } from '../types/index.ts';

function makeEvent(type: string, actor: AuditEvent['actor'] = 'system', payload: Record<string, any> = {}): AuditEvent {
  return {
    id: `ev-${type}`,
    invoice_id: 'inv-1',
    type: type as AuditEvent['type'],
    ts: '2026-11-27T10:00:00Z',
    actor,
    payload,
  };
}

describe('Activity Timeline Whitelist & Formatting', () => {
  it('whitelist skips exported and unknown event types', () => {
    const events = [
      makeEvent('received', 'system'),
      makeEvent('exported', 'local user' as any, { filename: 'invoices_export.xlsx' }),
      makeEvent('extracted', 'system'),
      makeEvent('some_future_unknown_event', 'system'),
      makeEvent('validated', 'system'),
      makeEvent('confidence_cleared', 'local user'),
      makeEvent('approved', 'local user'),
      makeEvent('note_added', 'local user', { text: 'Checked' }),
    ];

    const visible = filterAllowedAuditEvents(events);
    assert.deepEqual(
      visible.map((e) => e.type),
      ['received', 'extracted', 'validated', 'confidence_cleared', 'approved', 'note_added'],
    );
  });

  it('labels system events as "system" and human actions with actor name', () => {
    assert.equal(getAuditActorLabel(makeEvent('received', 'system')), 'system');
    assert.equal(getAuditActorLabel(makeEvent('extracted', 'system')), 'system');
    assert.equal(getAuditActorLabel(makeEvent('validated', 'system')), 'system');
    assert.equal(getAuditActorLabel(makeEvent('approved', 'local user')), 'local user');
    assert.equal(getAuditActorLabel(makeEvent('confidence_cleared', 'Priya Sharma' as any)), 'Priya Sharma');
  });

  it('renders corrected and confirmed confidence_cleared fields correctly', () => {
    const formatted = formatConfidenceClearedPayload({
      fields: [
        {
          name: 'invoice_date',
          action: 'corrected',
          before: '2026-10-16',
          after: '2026-10-18',
          confidence: 'low',
        },
        {
          name: 'vendor_name',
          action: 'confirmed',
          before: 'Acme Corp',
          after: 'Acme Corp',
          confidence: 'low',
        },
        {
          name: 'total',
          action: 'confirmed',
          before: '1180.0',
          after: '1180.0',
          confidence: 'low',
        },
      ],
    });

    assert.deepEqual(formatted.correctedLines, [
      'Invoice date 2026-10-16 -> 2026-10-18 (was low confidence)',
    ]);
    assert.equal(formatted.confirmedLine, 'Confirmed: Vendor, Total');
  });

  it('falls back gracefully for legacy confidence_cleared payloads', () => {
    const formatted = formatConfidenceClearedPayload({
      edited_fields: [],
      confirmed_fields: ['invoice_date'],
    });
    assert.deepEqual(formatted.correctedLines, []);
    assert.equal(formatted.confirmedLine, 'Confirmed: Invoice date');
  });
});
