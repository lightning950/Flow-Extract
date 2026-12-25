import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  CHAR_WARN_THRESHOLD,
  MAX_QUESTION_CHARS,
  SLOW_PENDING_THRESHOLD_MS,
  TABLE_PREVIEW_LIMIT,
  appendPendingChatTurn,
  buildDynamicStarterPrompts,
  clearAllChatStorage,
  deriveAskWorkspaceState,
  failPendingChatMessage,
  getCharacterCountState,
  getVisibleChatRows,
  getWorkingLoaderLabel,
  groupConversationsByRecency,
  loadLastActiveChatFromStorage,
  nextConversationNavIndex,
  resolvePendingChatMessage,
  saveLastActiveChatToStorage,
  shouldShowSourcesRow,
  shouldShowTrailingTable,
  sortChatRows,
  toggleAskTab,
} from './askPanel.ts';
import fs from 'node:fs';
import path from 'node:path';
import type { ChatMessage, ChatRow } from '../types/index.ts';

function makeRows(count: number): ChatRow[] {
  return Array.from({ length: count }, (_, i) => ({
    document_id: `DOC-${String(i + 1).padStart(4, '0')}`,
    invoice_id: String(i + 1),
    vendor: `Vendor ${i + 1}`,
    date: '2026-10-01',
    total: 100 * (i + 1),
    currency: 'INR',
  }));
}

describe('askPanel helpers', () => {
  it('toggleAskTab switches to ask from review/activity and back to review from ask', () => {
    assert.equal(toggleAskTab('review'), 'ask');
    assert.equal(toggleAskTab('activity'), 'ask');
    assert.equal(toggleAskTab('ask'), 'review');
  });

  it('getVisibleChatRows limits to 5 rows initially and shows all when expanded', () => {
    const rows = makeRows(8);
    const collapsed = getVisibleChatRows(rows, false);
    assert.equal(collapsed.visibleRows.length, TABLE_PREVIEW_LIMIT);
    assert.equal(collapsed.totalCount, 8);
    assert.equal(collapsed.hasMore, true);

    const expanded = getVisibleChatRows(rows, true);
    assert.equal(expanded.visibleRows.length, 8);
    assert.equal(expanded.hasMore, false);
  });

  it('shouldShowSourcesRow hides sources when a table is rendered', () => {
    assert.equal(
      shouldShowSourcesRow({ sources: ['DOC-0001'], rows: makeRows(2) }),
      false
    );
    assert.equal(
      shouldShowSourcesRow({ sources: ['DOC-0001'], rows: [] }),
      true
    );
    assert.equal(shouldShowSourcesRow({ sources: [], rows: [] }), false);
  });

  it('loader transitions working -> done and working -> error while preserving earlier done messages', () => {
    let msgs: ChatMessage[] = [];

    // First question starts as working
    msgs = appendPendingChatTurn(msgs, 'Total spend?', 'u-1', 'a-1');
    assert.equal(msgs.length, 2);
    assert.equal(msgs[1].loaderStatus, 'working');

    // First answer arrives -> done
    msgs = resolvePendingChatMessage(msgs, 'a-1', {
      answer: 'Total spend is INR 1,000.',
      tool_calls: [{ name: 'get_spend_summary', args: {} }],
      sources: ['DOC-0001'],
      rows: [],
    });
    assert.equal(msgs[1].loaderStatus, 'done');
    assert.equal(msgs[1].content, 'Total spend is INR 1,000.');

    // Second question starts as working; earlier message stays done with same id
    msgs = appendPendingChatTurn(msgs, 'Show GST mismatches', 'u-2', 'a-2');
    assert.equal(msgs.length, 4);
    assert.equal(msgs[1].id, 'a-1');
    assert.equal(msgs[1].loaderStatus, 'done');
    assert.equal(msgs[3].id, 'a-2');
    assert.equal(msgs[3].loaderStatus, 'working');

    // Second request fails -> error, first message still done
    msgs = failPendingChatMessage(msgs, 'a-2', 'Request timed out');
    assert.equal(msgs[1].loaderStatus, 'done');
    assert.equal(msgs[3].loaderStatus, 'error');
    assert.equal(msgs[3].error, true);
    assert.equal(msgs[3].content, 'Request timed out');

    // Third request hits tool-call cap (complete=false) -> error loader state + drops fallback rows
    msgs = appendPendingChatTurn(msgs, 'Complex query', 'u-3', 'a-3');
    msgs = resolvePendingChatMessage(msgs, 'a-3', {
      answer: 'Partial summary of what was gathered.',
      tool_calls: [{ name: 'get_tax_breakdown', args: {} }],
      sources: ['DOC-0001'],
      rows: makeRows(2),
      complete: false,
      total_ms: 12345,
    });
    assert.equal(msgs[5].loaderStatus, 'error');
    assert.equal(msgs[5].complete, false);
    assert.deepEqual(msgs[5].rows, []);
  });

  it('derives workspace states, dynamic starter prompts, char counter, and system response kinds', () => {
    assert.equal(deriveAskWorkspaceState(0, 0), 'empty_workspace');
    assert.equal(deriveAskWorkspaceState(5, 0), 'no_valid_invoices');
    assert.equal(deriveAskWorkspaceState(5, 3), 'ready');

    const prompts = buildDynamicStarterPrompts(['Other', 'IT Hardware'], ['Clicktech Retail']);
    assert.equal(prompts.length, 4);
    assert.equal(prompts[0], 'Total spend on IT Hardware');
    assert.equal(prompts[2], 'GST breakdown for Clicktech Retail');

    assert.equal(getCharacterCountState('short').showCounter, false);
    assert.equal(getCharacterCountState('x'.repeat(CHAR_WARN_THRESHOLD)).showCounter, true);
    assert.equal(getCharacterCountState('x'.repeat(MAX_QUESTION_CHARS + 1)).isOverLimit, true);

    let msgs: ChatMessage[] = appendPendingChatTurn([], 'Capital of France?', 'u-off', 'a-off');
    msgs = resolvePendingChatMessage(
      msgs,
      'a-off',
      { kind: 'off_topic', answer: 'Only invoices.', tool_calls: [], sources: [], rows: [] },
      'Capital of France?'
    );
    assert.equal(msgs[1].kind, 'off_topic');
    assert.equal(msgs[1].questionText, 'Capital of France?');

    let errMsgs: ChatMessage[] = appendPendingChatTurn([], 'Total spend?', 'u-err', 'a-err');
    errMsgs = resolvePendingChatMessage(
      errMsgs,
      'a-err',
      { kind: 'error', answer: 'Rate limited.', tool_calls: [], sources: [], rows: [], complete: false },
      'Total spend?'
    );
    assert.equal(errMsgs[1].kind, 'error');
    assert.equal(errMsgs[1].error, true);
    assert.equal(errMsgs[1].questionText, 'Total spend?');
  });

  it('suppresses trailing table and sources when structured report is present, and verifies AuditReport collapse defaults', () => {
    const fakeReport = { scope: { included_count: 11, total_count: 11 } };
    assert.equal(
      shouldShowTrailingTable({ complete: true, error: false, rows: makeRows(3), report: fakeReport }),
      false
    );
    assert.equal(
      shouldShowSourcesRow({ sources: ['DOC-0001'], rows: [], report: fakeReport }),
      false
    );
    assert.equal(
      shouldShowTrailingTable({ complete: true, error: false, rows: makeRows(3), report: null }),
      true
    );

    const reportSrc = fs.readFileSync(
      path.resolve(import.meta.dirname, '..', 'components', 'AuditReport.tsx'),
      'utf-8'
    );
    assert.ok(reportSrc.includes('findings: true'));
    assert.ok(reportSrc.includes('vendors: false'));
    assert.ok(reportSrc.includes('monthly: false'));
    assert.ok(reportSrc.includes('gst: false'));
    assert.ok(reportSrc.includes('fees: false'));
    assert.ok(reportSrc.includes('anomalies: false'));
    assert.ok(reportSrc.includes('notDeterminable: false'));
  });

  it('sortChatRows preserves tool order when sortKey is null and sorts stably by key with doc_id tie-break', () => {
    const rows = [
      { document_id: 'DOC-0003', invoice_id: '2', vendor: 'B', date: '2026-08-12', total: 500, currency: 'INR' },
      { document_id: 'DOC-0002', invoice_id: '1', vendor: 'A', date: '2026-09-03', total: 500, currency: 'INR' },
      { document_id: 'DOC-0001', invoice_id: '12', vendor: 'C', date: '2026-03-01', total: 949, currency: 'INR' },
    ];
    assert.deepEqual(sortChatRows(rows, null, 'desc').map((r) => r.document_id), ['DOC-0003', 'DOC-0002', 'DOC-0001']);
    assert.deepEqual(sortChatRows(rows, 'total', 'desc').map((r) => r.document_id), ['DOC-0001', 'DOC-0002', 'DOC-0003']);
    assert.deepEqual(sortChatRows(rows, 'total', 'asc').map((r) => r.document_id), ['DOC-0002', 'DOC-0003', 'DOC-0001']);
  });

  it('uses 8s threshold for slow pending label and removes Done in / Failed after text from AskPanel', () => {
    assert.equal(SLOW_PENDING_THRESHOLD_MS, 8000);
    assert.equal(getWorkingLoaderLabel(false), 'Thinking');
    assert.equal(getWorkingLoaderLabel(true), 'Still working, this one needs a few steps');

    const askSrc = fs.readFileSync(
      path.resolve(import.meta.dirname, '..', 'components', 'AskPanel.tsx'),
      'utf-8'
    );
    assert.ok(askSrc.includes('showTimer={false}'));
    assert.equal(askSrc.includes('Done in'), false);
    assert.equal(askSrc.includes('Failed after'), false);
    assert.ok(askSrc.includes('errorLabel="Stopped"'));
  });

  it('groups conversations by Today / Yesterday / Earlier, filters by search, and navigates via keyboard', () => {
    const now = new Date('2026-12-25T12:00:00Z');
    const convs = [
      { id: '1', title: 'Audit', title_source: 'auto' as const, created_at: '', updated_at: '2026-12-25T10:00:00Z', message_count: 2, preview: '11 invoices' },
      { id: '2', title: 'GST: Clicktech', title_source: 'auto' as const, created_at: '', updated_at: '2026-12-24T10:00:00Z', message_count: 4, preview: 'CGST + SGST' },
      { id: '3', title: 'Earlier chat', title_source: 'auto' as const, created_at: '', updated_at: '2026-12-20T10:00:00Z', message_count: 1, preview: 'Old' },
    ];
    const grouped = groupConversationsByRecency(convs, '', now);
    assert.equal(grouped.Today.length, 1);
    assert.equal(grouped.Yesterday.length, 1);
    assert.equal(grouped.Earlier.length, 1);

    const filtered = groupConversationsByRecency(convs, 'clicktech', now);
    assert.equal(filtered.Yesterday.length, 1);
    assert.equal(filtered.Today.length, 0);

    assert.equal(nextConversationNavIndex(-1, 'ArrowDown', 3), 0);
    assert.equal(nextConversationNavIndex(0, 'ArrowDown', 3), 1);
    assert.equal(nextConversationNavIndex(2, 'ArrowDown', 3), 2);
    assert.equal(nextConversationNavIndex(2, 'ArrowUp', 3), 1);
  });

  it('saves, loads, and clears localStorage chat cache safely', () => {
    const store = new Map<string, string>();
    (globalThis as any).localStorage = {
      get length() { return store.size; },
      key: (i: number) => Array.from(store.keys())[i] ?? null,
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => { store.set(k, v); },
      removeItem: (k: string) => { store.delete(k); },
    };

    saveLastActiveChatToStorage('wshash1', 'conv_1', [
      { id: 'u1', role: 'user', content: 'Total spend?' },
    ]);
    const loaded = loadLastActiveChatFromStorage('wshash1');
    assert.equal(loaded?.conversationId, 'conv_1');
    assert.equal(loaded?.messages.length, 1);

    clearAllChatStorage();
    assert.equal(loadLastActiveChatFromStorage('wshash1'), null);
    delete (globalThis as any).localStorage;
  });
});
