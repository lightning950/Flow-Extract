import type { ChatMessage, ChatResponse, ChatRow } from '../types';

export type RightPanelTab = 'review' | 'activity' | 'ask';
export type AskWorkspaceState = 'empty_workspace' | 'no_valid_invoices' | 'ready';

export const TABLE_PREVIEW_LIMIT = 5;
export const MAX_QUESTION_CHARS = 1000;
export const CHAR_WARN_THRESHOLD = 800;
export const SLOW_PENDING_THRESHOLD_MS = 8000;

export function getWorkingLoaderLabel(isSlowPending: boolean): string {
  return isSlowPending ? 'Still working, this one needs a few steps' : 'Thinking';
}

export function toggleAskTab(current: RightPanelTab): RightPanelTab {
  return current === 'ask' ? 'review' : 'ask';
}

export function deriveAskWorkspaceState(
  totalInvoices: number,
  validCount: number
): AskWorkspaceState {
  if (totalInvoices === 0) return 'empty_workspace';
  if (validCount === 0) return 'no_valid_invoices';
  return 'ready';
}

export function getCharacterCountState(text: string): {
  length: number;
  showCounter: boolean;
  isOverLimit: boolean;
} {
  const length = text.length;
  return {
    length,
    showCounter: length >= CHAR_WARN_THRESHOLD,
    isOverLimit: length > MAX_QUESTION_CHARS,
  };
}

export function buildDynamicStarterPrompts(
  categories: string[] = [],
  vendors: string[] = []
): string[] {
  const topCat = categories.find((c) => c && c !== 'Other') || categories[0];
  const topVendor = vendors.find((v) => Boolean(v && v.trim()));
  return [
    topCat ? `Total spend on ${topCat}` : 'Total spend by category',
    'What still needs review?',
    topVendor ? `GST breakdown for ${topVendor}` : 'Show GST mismatches',
    'Check line-item totals',
  ];
}

export type ChatTableSortKey =
  | 'document_id'
  | 'invoice_number'
  | 'vendor'
  | 'date'
  | 'subtotal'
  | 'cgst'
  | 'sgst'
  | 'igst'
  | 'tax_total'
  | 'total';

export function sortChatRows(
  rows: ChatRow[],
  sortKey: ChatTableSortKey | null,
  sortOrder: 'asc' | 'desc'
): ChatRow[] {
  if (!sortKey) return rows;
  const copy = [...rows];
  const numericKeys = new Set<ChatTableSortKey>(['subtotal', 'cgst', 'sgst', 'igst', 'tax_total', 'total']);
  copy.sort((a, b) => {
    let cmp = 0;
    if (numericKeys.has(sortKey)) {
      cmp = Number(a[sortKey] ?? 0) - Number(b[sortKey] ?? 0);
    } else {
      cmp = String(a[sortKey] ?? '').localeCompare(String(b[sortKey] ?? ''), undefined, { sensitivity: 'base' });
    }
    if (cmp === 0) {
      return a.document_id.localeCompare(b.document_id);
    }
    return sortOrder === 'asc' ? cmp : -cmp;
  });
  return copy;
}

export function getVisibleChatRows(
  rows: ChatRow[] | undefined,
  showAll: boolean
): { visibleRows: ChatRow[]; totalCount: number; hasMore: boolean } {
  if (!rows || rows.length === 0) {
    return { visibleRows: [], totalCount: 0, hasMore: false };
  }
  if (showAll || rows.length <= TABLE_PREVIEW_LIMIT) {
    return { visibleRows: rows, totalCount: rows.length, hasMore: false };
  }
  return {
    visibleRows: rows.slice(0, TABLE_PREVIEW_LIMIT),
    totalCount: rows.length,
    hasMore: true,
  };
}

export function shouldShowSourcesRow(msg: Pick<ChatMessage, 'sources' | 'rows' | 'report'>): boolean {
  if (msg.report) return false;
  const hasTable = Boolean(msg.rows && msg.rows.length > 0);
  if (hasTable) return false;
  return Boolean(msg.sources && msg.sources.length > 0);
}

export function shouldShowTrailingTable(
  msg: Pick<ChatMessage, 'complete' | 'error' | 'rows' | 'report'>
): boolean {
  if (msg.report) return false;
  return msg.complete !== false && !msg.error && Boolean(msg.rows && msg.rows.length > 0);
}

export function appendPendingChatTurn(
  messages: ChatMessage[],
  question: string,
  userId: string,
  assistantId: string
): ChatMessage[] {
  const userMsg: ChatMessage = {
    id: userId,
    role: 'user',
    content: question,
  };
  const pendingAssistantMsg: ChatMessage = {
    id: assistantId,
    role: 'assistant',
    content: '',
    questionText: question,
    loaderStatus: 'working',
  };
  return [...messages, userMsg, pendingAssistantMsg];
}

export function resolvePendingChatMessage(
  messages: ChatMessage[],
  assistantId: string,
  res: ChatResponse,
  questionText?: string
): ChatMessage[] {
  const kind = res.kind || 'answer';
  const isErr = kind === 'error';
  const isComplete = res.complete !== false;
  return messages.map((m) =>
    m.id === assistantId
      ? {
          ...m,
          kind,
          content: res.answer,
          toolCalls: res.tool_calls,
          sources: res.sources,
          rows: !isErr && isComplete && kind === 'answer' && !res.report ? res.rows : [],
          rowsTotals: !isErr && isComplete && kind === 'answer' && !res.report ? (res.rows_totals ?? null) : null,
          report: !isErr && isComplete && kind === 'answer' ? (res.report ?? null) : null,
          error: isErr,
          complete: isComplete,
          totalMs: res.total_ms,
          counts: res.counts,
          done: res.done,
          total: res.total,
          questionText: questionText ?? m.questionText,
          loaderStatus: isErr || !isComplete ? 'error' : kind === 'indexing' ? 'working' : 'done',
        }
      : m
  );
}

export function failPendingChatMessage(
  messages: ChatMessage[],
  assistantId: string,
  detail: string,
  questionText?: string
): ChatMessage[] {
  return messages.map((m) =>
    m.id === assistantId
      ? {
          ...m,
          kind: 'error',
          content: detail,
          error: true,
          questionText: questionText ?? m.questionText,
          loaderStatus: 'error',
        }
      : m
  );
}
