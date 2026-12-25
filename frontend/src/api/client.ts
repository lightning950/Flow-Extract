import axios from 'axios';
import type { KPIs, InvoiceSummaryItem, InvoiceDetailResponse, InvoiceData, AuditEvent, FieldConfidence, ConfidenceNote, ChatResponse, ConversationSummary, SuggestionsPayload, UsageMemorySummary } from '../types';

const api = axios.create({
  baseURL: '/api',
  timeout: 15000,
});

export const fetchMetrics = async (): Promise<KPIs> => {
  const { data } = await api.get<KPIs>('/metrics');
  return data;
};

export const fetchInvoices = async (filterStatus?: string, search?: string): Promise<InvoiceSummaryItem[]> => {
  const params: Record<string, string> = {};
  if (filterStatus && filterStatus !== 'ALL') {
    params.filter_status = filterStatus.toLowerCase();
  }
  if (search && search.trim()) {
    params.search = search.trim();
  }
  const { data } = await api.get<InvoiceSummaryItem[]>('/invoices', { params });
  return data;
};

export const fetchInvoiceDetail = async (id: string): Promise<InvoiceDetailResponse> => {
  const { data } = await api.get<InvoiceDetailResponse>(`/invoices/${id}`);
  return data;
};

export const fetchInvoiceEvents = async (id: string): Promise<AuditEvent[]> => {
  const { data } = await api.get<AuditEvent[]>(`/invoices/${id}/events`);
  return data;
};

export const addInvoiceNote = async (id: string, text: string): Promise<AuditEvent> => {
  const { data } = await api.post<AuditEvent>(`/invoices/${id}/notes`, { text });
  return data;
};

export const saveInvoiceCorrection = async (
  id: string,
  invoiceData: InvoiceData,
  approve?: boolean,
  confirmedFields?: string[]
): Promise<{
  status: string;
  needs_review: boolean;
  human_reviewed: boolean;
  invoice: InvoiceData;
  humanized_issues: any[];
  field_confidences?: FieldConfidence[];
  confidence_notes?: ConfidenceNote[];
}> => {
  const payload = {
    ...invoiceData,
    ...(approve ? { __approve: true } : {}),
    ...(confirmedFields && confirmedFields.length > 0 ? { confirmed_fields: confirmedFields } : {}),
  };
  const { data } = await api.post(`/invoices/${id}`, payload);
  return data;
};

export const rejectInvoice = async (id: string, reason?: string): Promise<InvoiceDetailResponse> => {
  const { data } = await api.post<InvoiceDetailResponse>(`/invoices/${id}/reject`, { reason });
  return data;
};

export const restoreInvoice = async (id: string): Promise<InvoiceDetailResponse> => {
  const { data } = await api.post<InvoiceDetailResponse>(`/invoices/${id}/restore`);
  return data;
};

export const deleteInvoice = async (id: string): Promise<{ status: string; id: string }> => {
  const { data } = await api.delete<{ status: string; id: string }>(`/invoices/${id}`);
  return data;
};

export const getPreviewUrl = (id: string, page = 0): string => {
  return `/api/invoices/${id}/preview?page=${page}&t=${Date.now()}`;
};

export const getExportUrl = (): string => {
  return '/api/export';
};


export const getExportExcelUrl = (): string => {
  return '/api/export/excel';
};

export interface ExportExcelPayload {
  ids?: string[];
  search?: string;
  filters?: Record<string, any>;
}

export const exportExcel = async (payload?: ExportExcelPayload): Promise<void> => {
  const response = await api.post('/export/excel', payload || {}, {
    responseType: 'blob',
  });

  let filename = 'invoices_export.xlsx';
  const disposition = response.headers['content-disposition'];
  if (disposition && typeof disposition === 'string' && disposition.includes('filename=')) {
    const match = disposition.match(/filename="?([^"]+)"?/);
    if (match && match[1]) {
      filename = match[1];
    }
  }

  const blob = new Blob([response.data], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  });
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
};

export const uploadInvoiceFile = async (file: File): Promise<InvoiceDetailResponse> => {
  const formData = new FormData();
  formData.append('file', file);
  // Do NOT set Content-Type header manually: Axios automatically attaches
  // the required multipart boundary when passing FormData.
  const { data } = await api.post<InvoiceDetailResponse>('/invoices/upload', formData, {
    timeout: 120000, // LLM extraction can take up to 30-45s
  });
  return data;
};

export const askInvoices = async (
  message: string,
  history: Array<{ role: string; content: string }> = [],
  signal?: AbortSignal,
  focusDocId?: string | null
): Promise<ChatResponse> => {
  const { data } = await api.post<ChatResponse>(
    '/chat',
    { message, history, focus_doc_id: focusDocId || undefined },
    { timeout: 60000, signal }
  );
  return data;
};

export interface ChatStreamCallbacks {
  onStatus?: (text: string) => void;
  onData?: (payload: {
    rows?: ChatResponse['rows'];
    rows_totals?: ChatResponse['rows_totals'];
    report?: ChatResponse['report'];
    invoice_card?: ChatResponse['invoice_card'];
  }) => void;
  onDelta?: (text: string) => void;
}

export const askInvoicesStream = async (
  message: string,
  history: Array<{ role: string; content: string; tool_calls?: any[]; sources?: string[] }> = [],
  callbacks: ChatStreamCallbacks = {},
  signal?: AbortSignal,
  conversationId?: string | null,
  focusDocId?: string | null
): Promise<ChatResponse> => {
  const resp = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      message,
      history,
      conversation_id: conversationId || undefined,
      focus_doc_id: focusDocId || undefined,
    }),
    signal,
  });
  if (!resp.ok || !resp.body) {
    throw new Error(`Request failed (${resp.status})`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let streamedAnswer = '';
  let streamedRows: ChatResponse['rows'] = [];
  let streamedTotals: ChatResponse['rows_totals'] = null;
  let streamedReport: ChatResponse['report'] = null;
  let streamedInvoiceCard: ChatResponse['invoice_card'] = null;
  let finalEvent: any = null;

  const processBlock = (block: string) => {
    const lines = block.split('\n');
    let evType = 'message';
    let dataStr = '';
    for (const line of lines) {
      if (line.startsWith('event:')) evType = line.slice(6).trim();
      else if (line.startsWith('data:')) dataStr += line.slice(5).trim();
    }
    if (!dataStr) return;
    const payload = JSON.parse(dataStr);
    if (evType === 'status') {
      callbacks.onStatus?.(payload.text || '');
    } else if (evType === 'data') {
      streamedRows = payload.rows || [];
      streamedTotals = payload.rows_totals ?? null;
      streamedReport = payload.report ?? null;
      streamedInvoiceCard = payload.invoice_card ?? null;
      callbacks.onData?.({
        rows: streamedRows,
        rows_totals: streamedTotals,
        report: streamedReport,
        invoice_card: streamedInvoiceCard,
      });
    } else if (evType === 'delta') {
      const txt = payload.text || '';
      streamedAnswer += txt;
      callbacks.onDelta?.(streamedAnswer);
    } else if (evType === 'final') {
      finalEvent = payload;
    }
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx = buffer.indexOf('\n\n');
    while (idx !== -1) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      if (block.trim()) processBlock(block);
      idx = buffer.indexOf('\n\n');
    }
  }
  if (buffer.trim()) processBlock(buffer);

  return {
    kind: finalEvent?.kind || 'answer',
    answer: finalEvent?.answer ?? streamedAnswer,
    tool_calls: finalEvent?.tool_calls || [],
    sources: finalEvent?.sources || [],
    rows: streamedRows,
    rows_totals: streamedTotals,
    report: streamedReport,
    invoice_card: streamedInvoiceCard,
    outcome: finalEvent?.outcome ?? null,
    complete: finalEvent?.complete ?? true,
    total_ms: finalEvent?.total_ms,
    counts: finalEvent?.counts,
    done: finalEvent?.done,
    total: finalEvent?.total,
    error_code: finalEvent?.error_code,
    used_context: finalEvent?.used_context,
    cached: finalEvent?.cached,
    conversation_id: finalEvent?.conversation_id,
    suggestions: finalEvent?.suggestions,
  };
};

export interface WorkspaceJobItem {
  id: string;
  invoice_id: string;
  status: 'queued' | 'running' | 'done' | 'failed';
  attempts: number;
  last_error?: string | null;
}

export const fetchJobs = async (): Promise<WorkspaceJobItem[]> => {
  const { data } = await api.get<WorkspaceJobItem[]>('/jobs');
  return data;
};

export const retryJob = async (jobId: string): Promise<void> => {
  await api.post(`/jobs/${jobId}/retry`);
};

export const deleteWorkspace = async (): Promise<void> => {
  await api.delete('/workspace');
};

export const fetchChatHistory = async (): Promise<{
  workspace_hash?: string;
  active_conversation_id?: string | null;
  messages: Array<{ id: string; conversation_id?: string; role: 'user' | 'assistant'; content: string; payload?: any }>;
}> => {
  const { data } = await api.get<{
    workspace_hash?: string;
    active_conversation_id?: string | null;
    messages: Array<{ id: string; conversation_id?: string; role: 'user' | 'assistant'; content: string; payload?: any }>;
  }>('/chat/history');
  return {
    workspace_hash: data.workspace_hash,
    active_conversation_id: data.active_conversation_id ?? null,
    messages: data.messages || [],
  };
};

export const clearChatHistory = async (conversationId?: string | null): Promise<void> => {
  await api.delete('/chat/history', {
    params: conversationId ? { conversation_id: conversationId } : undefined,
  });
};

export const fetchConversations = async (): Promise<{
  workspace_hash: string;
  conversations: ConversationSummary[];
  recent_questions: string[];
}> => {
  const { data } = await api.get<{
    workspace_hash: string;
    conversations: ConversationSummary[];
    recent_questions: string[];
  }>('/conversations');
  return data;
};

export const createConversation = async (): Promise<{
  conversation: ConversationSummary;
  evicted_title?: string | null;
}> => {
  const { data } = await api.post<{
    conversation: ConversationSummary;
    evicted_title?: string | null;
  }>('/conversations');
  return data;
};

export const renameConversation = async (
  conversationId: string,
  title: string
): Promise<ConversationSummary> => {
  const { data } = await api.patch<{ conversation: ConversationSummary }>(
    `/conversations/${conversationId}`,
    { title }
  );
  return data.conversation;
};

export const deleteConversation = async (conversationId: string): Promise<void> => {
  await api.delete(`/conversations/${conversationId}`);
};

export const restoreConversation = async (conversationId: string): Promise<ConversationSummary> => {
  const { data } = await api.post<{ conversation: ConversationSummary }>(
    `/conversations/${conversationId}/restore`
  );
  return data.conversation;
};

export const fetchConversationMessages = async (
  conversationId: string
): Promise<{
  conversation: ConversationSummary;
  messages: Array<{ id: string; conversation_id?: string; role: 'user' | 'assistant'; content: string; payload?: any }>;
}> => {
  const { data } = await api.get<{
    conversation: ConversationSummary;
    messages: Array<{ id: string; conversation_id?: string; role: 'user' | 'assistant'; content: string; payload?: any }>;
  }>(`/conversations/${conversationId}/messages`);
  return data;
};

export const fetchSuggestions = async (conversationId?: string | null): Promise<SuggestionsPayload> => {
  const { data } = await api.get<SuggestionsPayload>('/suggestions', {
    params: conversationId ? { conversation_id: conversationId } : undefined,
  });
  return data;
};

export const recordVisitSnapshot = async (): Promise<void> => {
  await api.post('/chat/snapshot');
};

export const fetchUsageMemory = async (): Promise<UsageMemorySummary> => {
  const { data } = await api.get<UsageMemorySummary>('/memory');
  return data;
};

export const clearUsageMemory = async (): Promise<void> => {
  await api.delete('/memory');
};

export const setPersonalizationEnabled = async (enabled: boolean): Promise<boolean> => {
  const { data } = await api.patch<{ personalization_enabled: boolean }>('/memory/personalization', { enabled });
  return data.personalization_enabled;
};
