import type { ChatMessage, ChatResponse, ChatRow } from '../types';

export type RightPanelTab = 'review' | 'activity' | 'ask';

export const TABLE_PREVIEW_LIMIT = 5;

export function toggleAskTab(current: RightPanelTab): RightPanelTab {
  return current === 'ask' ? 'review' : 'ask';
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

export function shouldShowSourcesRow(msg: Pick<ChatMessage, 'sources' | 'rows'>): boolean {
  const hasTable = Boolean(msg.rows && msg.rows.length > 0);
  if (hasTable) return false;
  return Boolean(msg.sources && msg.sources.length > 0);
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
    loaderStatus: 'working',
  };
  return [...messages, userMsg, pendingAssistantMsg];
}

export function resolvePendingChatMessage(
  messages: ChatMessage[],
  assistantId: string,
  res: ChatResponse
): ChatMessage[] {
  const isComplete = res.complete !== false;
  return messages.map((m) =>
    m.id === assistantId
      ? {
          ...m,
          content: res.answer,
          toolCalls: res.tool_calls,
          sources: res.sources,
          rows: isComplete ? res.rows : [],
          complete: isComplete,
          totalMs: res.total_ms,
          loaderStatus: isComplete ? 'done' : 'error',
        }
      : m
  );
}

export function failPendingChatMessage(
  messages: ChatMessage[],
  assistantId: string,
  detail: string
): ChatMessage[] {
  return messages.map((m) =>
    m.id === assistantId
      ? {
          ...m,
          content: detail,
          error: true,
          loaderStatus: 'error',
        }
      : m
  );
}
