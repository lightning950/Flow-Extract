import React, { useEffect, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type {
  ChatMessage,
  ChatRow,
  ChatRowsTotals,
  ConversationSummary,
  InvoiceCardData,
  SuggestionChip,
  SuggestionsPayload,
  UsageMemorySummary,
} from '../types';
import {
  askInvoicesStream,
  clearUsageMemory,
  createConversation,
  deleteConversation,
  fetchChatHistory,
  fetchConversationMessages,
  fetchConversations,
  fetchSuggestions,
  fetchUsageMemory,
  recordVisitSnapshot,
  renameConversation,
  restoreConversation,
  setPersonalizationEnabled,
} from '../api/client';
import { formatDisplayDate, formatMoney } from '../utils/format';
import {
  MAX_QUESTION_CHARS,
  appendPendingChatTurn,
  buildDynamicStarterPrompts,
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
  SLOW_PENDING_THRESHOLD_MS,
  type ChatTableSortKey,
} from '../utils/askPanel';
import { isNetworkOfflineError, useArcState, type ArcState } from '../utils/arcState';
import { Arc } from './Arc';
import { ArcStatus } from './ArcStatus';
import { AuditReport } from './AuditReport';
import LatticeLoader from './LatticeLoader';

export interface AskWorkspaceMeta {
  totalInvoices: number;
  validCount: number;
  rejectedCount: number;
  duplicateCount: number;
  categories: string[];
  vendors: string[];
}

interface AskPanelProps {
  isActive: boolean;
  onSelectDocId: (docId: string) => void;
  focusDocId?: string | null;
  workspaceMeta?: AskWorkspaceMeta;
  onRequestImport?: () => void;
  onShowQueueTab?: (tab: 'REJECTED' | 'NEEDS_REVIEW') => void;
  onAnswerArrived?: () => void;
}

const ChatInvoiceCard: React.FC<{
  card: InvoiceCardData;
  onSelectDocId: (docId: string) => void;
}> = ({ card, onSelectDocId }) => {
  const cur = card.currency || 'INR';
  return (
    <div className="ask-invoice-card">
      <div className="ask-invoice-card-head">
        <button
          type="button"
          className="chat-doc-link"
          onClick={() => onSelectDocId(card.doc_id)}
        >
          {card.doc_id}
        </button>
        <span className="ask-invoice-card-num">{card.invoice_number || '—'}</span>
        {card.gl_category && <span className="ask-invoice-card-cat">{card.gl_category}</span>}
      </div>
      <div className="ask-invoice-card-vendor" title={card.vendor || ''}>
        {card.vendor || 'Unknown vendor'}
        {card.date ? ` · ${formatDisplayDate(card.date)}` : ''}
      </div>
      <div className="ask-invoice-card-grid">
        <div>
          <span className="ask-invoice-card-lbl">Subtotal</span>
          <span className="ask-invoice-card-val">
            {card.subtotal != null ? formatMoney(card.subtotal, cur) : '—'}
          </span>
        </div>
        <div>
          <span className="ask-invoice-card-lbl">Tax</span>
          <span className="ask-invoice-card-val">
            {card.tax_total != null ? formatMoney(card.tax_total, cur) : '—'}
          </span>
        </div>
        <div>
          <span className="ask-invoice-card-lbl">Total</span>
          <span className="ask-invoice-card-val ask-invoice-card-total">
            {card.total != null ? formatMoney(card.total, cur) : '—'}
          </span>
        </div>
      </div>
    </div>
  );
};

const ChatRowsTable: React.FC<{
  rows: ChatRow[];
  rowsTotals?: ChatRowsTotals | null;
  onSelectDocId: (docId: string) => void;
}> = ({ rows, rowsTotals, onSelectDocId }) => {
  const [showAll, setShowAll] = useState(false);
  const [sortKey, setSortKey] = useState<ChatTableSortKey | null>(null);
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>('desc');

  const sortedRows = useMemo(
    () => sortChatRows(rows, sortKey, sortOrder),
    [rows, sortKey, sortOrder]
  );
  const { visibleRows, totalCount, hasMore } = getVisibleChatRows(sortedRows, showAll);

  const hasTaxCols = rows.some(
    (r) => r.subtotal !== undefined || r.tax_total !== undefined || r.cgst !== undefined
  );

  const toggleSort = (key: ChatTableSortKey) => {
    if (sortKey === key) {
      setSortOrder((prev) => (prev === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortKey(key);
      setSortOrder(key === 'vendor' || key === 'document_id' || key === 'invoice_number' ? 'asc' : 'desc');
    }
  };

  const renderSortHeader = (label: string, key: ChatTableSortKey, isNum = false, extraClass = '') => {
    const active = sortKey === key;
    const ariaSort = active ? (sortOrder === 'asc' ? 'ascending' : 'descending') : 'none';
    return (
      <th
        className={`${isNum ? 'num' : ''}${extraClass ? ` ${extraClass}` : ''}`}
        aria-sort={ariaSort}
      >
        <button
          type="button"
          className="chat-sort-btn"
          onClick={() => toggleSort(key)}
        >
          <span>{label}</span>
          {active && <span aria-hidden="true">{sortOrder === 'asc' ? ' ↑' : ' ↓'}</span>}
        </button>
      </th>
    );
  };

  const totCurr = rowsTotals?.currency && rowsTotals.currency !== 'MIXED' ? rowsTotals.currency : (rows[0]?.currency || 'INR');

  return (
    <div className="chat-table-wrap">
      <table className="chat-table">
        <thead>
          <tr>
            {renderSortHeader('Doc ID', 'document_id')}
            {hasTaxCols && renderSortHeader('Invoice #', 'invoice_number')}
            {renderSortHeader('Vendor', 'vendor')}
            {renderSortHeader('Date', 'date', false, 'chat-table-date-col')}
            {hasTaxCols && renderSortHeader('Subtotal', 'subtotal', true)}
            {hasTaxCols && renderSortHeader('CGST', 'cgst', true)}
            {hasTaxCols && renderSortHeader('SGST', 'sgst', true)}
            {hasTaxCols && renderSortHeader('IGST', 'igst', true)}
            {hasTaxCols && renderSortHeader('Tax', 'tax_total', true)}
            {renderSortHeader('Total', 'total', true)}
          </tr>
        </thead>
        <tbody>
          {visibleRows.map((r) => (
            <tr key={r.document_id}>
              <td>
                <button
                  type="button"
                  className="chat-doc-link"
                  onClick={() => onSelectDocId(r.document_id)}
                  title={`Open ${r.document_id}`}
                >
                  {r.document_id}
                </button>
              </td>
              {hasTaxCols && <td className="chat-table-inv">{r.invoice_number || '—'}</td>}
              <td className="chat-table-vendor" title={r.vendor}>
                {r.vendor}
              </td>
              <td className="chat-table-date">{formatDisplayDate(r.date)}</td>
              {hasTaxCols && <td className="num">{formatMoney(r.subtotal ?? 0, r.currency)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(r.cgst ?? 0, r.currency)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(r.sgst ?? 0, r.currency)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(r.igst ?? 0, r.currency)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(r.tax_total ?? 0, r.currency)}</td>}
              <td className="num">{formatMoney(r.total, r.currency)}</td>
            </tr>
          ))}
        </tbody>
        {rowsTotals && rowsTotals.currency !== 'MIXED' && (
          <tfoot>
            <tr>
              <td>Total ({rowsTotals.count})</td>
              {hasTaxCols && <td />}
              <td />
              <td className="chat-table-date-col" />
              {hasTaxCols && <td className="num">{formatMoney(rowsTotals.subtotal, totCurr)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(rowsTotals.cgst, totCurr)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(rowsTotals.sgst, totCurr)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(rowsTotals.igst, totCurr)}</td>}
              {hasTaxCols && <td className="num">{formatMoney(rowsTotals.tax_total, totCurr)}</td>}
              <td className="num">{formatMoney(rowsTotals.total, totCurr)}</td>
            </tr>
          </tfoot>
        )}
      </table>
      {hasMore && (
        <button
          type="button"
          className="link chat-show-all-btn"
          onClick={() => setShowAll(true)}
        >
          Show all {totalCount}
        </button>
      )}
    </div>
  );
};

function mapServerMessages(
  rows: Array<{ id: string; role: 'user' | 'assistant'; content: string; payload?: any }>
): ChatMessage[] {
  return rows.map((m) => ({
    id: m.id,
    role: m.role,
    content: m.content,
    kind: m.payload?.kind,
    toolCalls: m.payload?.tool_calls,
    sources: m.payload?.sources,
    rows: m.payload?.report ? [] : m.payload?.rows,
    rowsTotals: m.payload?.report ? null : (m.payload?.rows_totals ?? null),
    report: m.payload?.report ?? null,
    complete: m.payload?.complete,
    outcome: m.payload?.outcome ?? null,
    loaderStatus: m.role === 'assistant' ? 'done' : undefined,
  }));
}

export const AskPanel: React.FC<AskPanelProps> = ({
  isActive,
  onSelectDocId,
  focusDocId,
  workspaceMeta,
  onRequestImport,
  onShowQueueTab,
  onAnswerArrived,
}) => {
  const [wsHash, setWsHash] = useState<string>('default');
  const [activeConvId, setActiveConvId] = useState<string | null>(() => {
    const cached = loadLastActiveChatFromStorage('default');
    return cached?.conversationId ?? null;
  });
  const [messagesByConv, setMessagesByConv] = useState<Record<string, ChatMessage[]>>(() => {
    const cached = loadLastActiveChatFromStorage('default');
    if (cached?.conversationId && cached.messages.length > 0) {
      return { [cached.conversationId]: cached.messages };
    }
    return {};
  });
  const [pendingByConv, setPendingByConv] = useState<Record<string, boolean>>({});
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [recentQuestions, setRecentQuestions] = useState<string[]>([]);
  const [recallIdx, setRecallIdx] = useState<number>(-1);
  const [panelView, setPanelView] = useState<'chat' | 'history' | 'memory'>('chat');
  const [suggestions, setSuggestions] = useState<SuggestionsPayload | null>(null);
  const [followups, setFollowups] = useState<SuggestionChip[]>([]);
  const [usageMemory, setUsageMemory] = useState<UsageMemorySummary | null>(null);
  const [memoryLoading, setMemoryLoading] = useState(false);
  const [historySearch, setHistorySearch] = useState('');
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [focusedConvIdx, setFocusedConvIdx] = useState<number>(-1);
  const [editingConvId, setEditingConvId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState('');
  const [undoDelete, setUndoDelete] = useState<{ id: string; title: string } | null>(null);
  const [noticeBanner, setNoticeBanner] = useState<string | null>(null);

  const [input, setInput] = useState('');
  const [isSlowPending, setIsSlowPending] = useState(false);
  const [lastQuestion, setLastQuestion] = useState<string | null>(null);

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const undoTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const noticeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortByConvRef = useRef<Record<string, AbortController>>({});
  const reqIdByConvRef = useRef<Record<string, number>>({});
  const activeConvIdRef = useRef<string | null>(activeConvId);
  activeConvIdRef.current = activeConvId;

  const currentKey = activeConvId || '__draft__';
  const messages = messagesByConv[currentKey] || [];
  const isLoading = Boolean(pendingByConv[currentKey]);

  const {
    arcState,
    isOnline,
    lastOutcome,
    setIsFocused,
    beginRequest,
    completeRequest,
    failRequest,
    cancelRequest,
    setForcedState,
  } = useArcState();

  const showInlineNotice = (msg: string) => {
    if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current);
    setNoticeBanner(msg);
    noticeTimerRef.current = setTimeout(() => setNoticeBanner(null), 4500);
  };

  // Dev-only state override hook for visual verification (excluded from production builds)
  useEffect(() => {
    if (!import.meta.env.DEV) return;
    const w = window as unknown as { __ARC_FORCE_STATE__?: (s: ArcState | null) => void };
    w.__ARC_FORCE_STATE__ = (s: ArcState | null) => setForcedState(s);
    return () => {
      delete w.__ARC_FORCE_STATE__;
    };
  }, [setForcedState]);

  const workspaceState = workspaceMeta
    ? deriveAskWorkspaceState(workspaceMeta.totalInvoices, workspaceMeta.validCount)
    : 'ready';
  const isEmptyWorkspace = workspaceState === 'empty_workspace';
  const starterPrompts = useMemo(
    () => buildDynamicStarterPrompts(workspaceMeta?.categories, workspaceMeta?.vendors),
    [workspaceMeta?.categories, workspaceMeta?.vendors]
  );
  const charState = useMemo(() => getCharacterCountState(input), [input]);

  const refreshConversations = async () => {
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const data = await fetchConversations();
      if (data.workspace_hash) setWsHash(data.workspace_hash);
      setConversations(data.conversations || []);
      setRecentQuestions(data.recent_questions || []);
    } catch {
      setHistoryError("I couldn't load saved chats right now.");
    } finally {
      setHistoryLoading(false);
    }
  };

  const refreshSuggestions = async (convId?: string | null) => {
    try {
      const s = await fetchSuggestions(convId ?? activeConvIdRef.current);
      setSuggestions(s);
    } catch {
      // ignore
    }
  };

  const refreshMemory = async () => {
    setMemoryLoading(true);
    try {
      const mem = await fetchUsageMemory();
      setUsageMemory(mem);
    } catch {
      // ignore
    } finally {
      setMemoryLoading(false);
    }
  };

  useEffect(() => {
    void refreshSuggestions(activeConvId);
  }, [activeConvId, workspaceMeta?.totalInvoices]);

  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === 'hidden') {
        void recordVisitSnapshot().catch(() => {});
      }
    };
    window.addEventListener('pagehide', onHide);
    document.addEventListener('visibilitychange', onHide);
    return () => {
      window.removeEventListener('pagehide', onHide);
      document.removeEventListener('visibilitychange', onHide);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchChatHistory()
      .then((hist) => {
        if (cancelled) return;
        const hash = hist.workspace_hash || 'default';
        setWsHash(hash);

        // Instant paint from workspace-scoped localStorage before reconciling
        const cached = loadLastActiveChatFromStorage(hash);
        if (cached?.conversationId && cached.messages.length > 0) {
          setActiveConvId((prev) => prev || cached.conversationId);
          setMessagesByConv((prev) =>
            prev[cached.conversationId!] ? prev : { ...prev, [cached.conversationId!]: cached.messages }
          );
        }

        const cid = hist.active_conversation_id || cached?.conversationId || null;
        if (cid) {
          setActiveConvId(cid);
          const mapped = mapServerMessages(hist.messages || []);
          setMessagesByConv((prev) => ({ ...prev, [cid]: mapped }));
          saveLastActiveChatToStorage(hash, cid, mapped);
        }
      })
      .catch(() => {});
    void refreshConversations();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (activeConvId && messages.length > 0) {
      saveLastActiveChatToStorage(wsHash, activeConvId, messages);
    }
  }, [wsHash, activeConvId, messages]);

  useEffect(() => {
    return () => {
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
      if (undoTimerRef.current) clearTimeout(undoTimerRef.current);
      if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current);
      Object.values(abortByConvRef.current).forEach((c) => c.abort());
    };
  }, []);

  useEffect(() => {
    if (isActive && panelView === 'chat' && !isEmptyWorkspace) {
      const t = setTimeout(() => inputRef.current?.focus(), 40);
      return () => clearTimeout(t);
    }
  }, [isActive, panelView, isEmptyWorkspace]);

  useEffect(() => {
    if (!isLoading) {
      setIsSlowPending(false);
      return;
    }
    const t = setTimeout(() => setIsSlowPending(true), SLOW_PENDING_THRESHOLD_MS);
    return () => clearTimeout(t);
  }, [isLoading]);

  useEffect(() => {
    if (scrollRef.current && panelView === 'chat') {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, isLoading, panelView]);

  const handleNewChat = async () => {
    if (messages.length === 0 || isLoading) return;
    try {
      const { conversation, evicted_title } = await createConversation();
      setActiveConvId(conversation.id);
      setMessagesByConv((prev) => ({ ...prev, [conversation.id]: [] }));
      setPanelView('chat');
      setRecallIdx(-1);
      if (evicted_title) {
        showInlineNotice(`Removed oldest chat "${evicted_title}" (30-chat limit)`);
      }
      void refreshConversations();
    } catch {
      showInlineNotice("Couldn't start a new chat right now");
    }
  };

  const handleOpenConversation = async (convId: string) => {
    setActiveConvId(convId);
    setPanelView('chat');
    setRecallIdx(-1);
    if (!messagesByConv[convId]) {
      try {
        const res = await fetchConversationMessages(convId);
        const mapped = mapServerMessages(res.messages || []);
        setMessagesByConv((prev) => ({ ...prev, [convId]: mapped }));
        saveLastActiveChatToStorage(wsHash, convId, mapped);
      } catch {
        showInlineNotice("Couldn't load that conversation");
      }
    }
  };

  const handleCommitRename = async (convId: string) => {
    const trimmed = editingTitle.trim();
    setEditingConvId(null);
    if (!trimmed) return;
    try {
      const updated = await renameConversation(convId, trimmed);
      setConversations((prev) => prev.map((c) => (c.id === convId ? updated : c)));
    } catch {
      showInlineNotice("Couldn't rename chat");
    }
  };

  const handleDeleteConversation = async (conv: ConversationSummary) => {
    try {
      await deleteConversation(conv.id);
      setConversations((prev) => prev.filter((c) => c.id !== conv.id));
      if (activeConvId === conv.id) {
        const remaining = conversations.filter((c) => c.id !== conv.id);
        if (remaining.length > 0) {
          void handleOpenConversation(remaining[0].id);
        } else {
          setActiveConvId(null);
        }
      }
      if (undoTimerRef.current) clearTimeout(undoTimerRef.current);
      setUndoDelete({ id: conv.id, title: conv.title });
      undoTimerRef.current = setTimeout(() => setUndoDelete(null), 6000);
    } catch {
      showInlineNotice("Couldn't delete chat");
    }
  };

  const handleUndoDelete = async () => {
    if (!undoDelete) return;
    const target = undoDelete;
    setUndoDelete(null);
    if (undoTimerRef.current) clearTimeout(undoTimerRef.current);
    try {
      const restored = await restoreConversation(target.id);
      setConversations((prev) => [restored, ...prev]);
      void handleOpenConversation(restored.id);
    } catch {
      showInlineNotice("Couldn't restore that chat");
    }
  };

  const runRequestForAssistantId = async (
    q: string,
    assistantId: string,
    targetConvId: string,
    reqId: number,
    historyPayload: Array<{ role: 'user' | 'assistant'; content: string; tool_calls?: any[]; sources?: string[] }>
  ) => {
    abortByConvRef.current[targetConvId]?.abort();
    const controller = new AbortController();
    abortByConvRef.current[targetConvId] = controller;

    const isLatestForConv = () =>
      reqId === reqIdByConvRef.current[targetConvId] && !controller.signal.aborted;

    try {
      const res = await askInvoicesStream(
        q,
        historyPayload,
        {
          onData: (dataPayload) => {
            if (!isLatestForConv()) return;
            setMessagesByConv((prev) => ({
              ...prev,
              [targetConvId]: (prev[targetConvId] || []).map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      rows: dataPayload.report ? [] : (dataPayload.rows || []),
                      rowsTotals: dataPayload.report ? null : (dataPayload.rows_totals ?? null),
                      report: dataPayload.report ?? null,
                      invoiceCard: dataPayload.invoice_card ?? m.invoiceCard ?? null,
                    }
                  : m
              ),
            }));
          },
          onDelta: (partialText) => {
            if (!isLatestForConv()) return;
            setMessagesByConv((prev) => ({
              ...prev,
              [targetConvId]: (prev[targetConvId] || []).map((m) =>
                m.id === assistantId ? { ...m, content: partialText } : m
              ),
            }));
          },
        },
        controller.signal,
        targetConvId.startsWith('__') ? undefined : targetConvId,
        focusDocId
      );
      if (!isLatestForConv()) return;

      setMessagesByConv((prev) => ({
        ...prev,
        [targetConvId]: resolvePendingChatMessage(prev[targetConvId] || [], assistantId, res, q),
      }));

      if (res.kind === 'indexing') {
        retryTimerRef.current = setTimeout(() => {
          void runRequestForAssistantId(q, assistantId, targetConvId, reqId, historyPayload);
        }, 1200);
        return;
      }

      if (activeConvIdRef.current === targetConvId) {
        completeRequest(res);
        setFollowups(res.suggestions || []);
      }
      onAnswerArrived?.();
      setPendingByConv((prev) => ({ ...prev, [targetConvId]: false }));
      void refreshConversations();
      void refreshSuggestions(targetConvId);
    } catch (err: any) {
      if (!isLatestForConv()) return;
      const navOnline = typeof navigator !== 'undefined' ? navigator.onLine : true;
      const offline = isNetworkOfflineError(err, navOnline);
      const detail = offline
        ? "I'm offline right now. Your draft and question are saved."
        : err?.response?.data?.detail ||
          err?.message ||
          "I couldn't complete that request. Click Retry to try again.";
      if (activeConvIdRef.current === targetConvId) {
        failRequest(err);
      }
      setMessagesByConv((prev) => ({
        ...prev,
        [targetConvId]: failPendingChatMessage(prev[targetConvId] || [], assistantId, detail, q),
      }));
      setPendingByConv((prev) => ({ ...prev, [targetConvId]: false }));
    }
  };

  const sendQuestion = async (questionText: string) => {
    const q = questionText.trim();
    if (!q || isLoading || isEmptyWorkspace || q.length > MAX_QUESTION_CHARS) return;

    setLastQuestion(q);
    setRecentQuestions((prev) => [...prev, q].slice(-50));
    setRecallIdx(-1);

    if (!isOnline) {
      failRequest(new Error('Network Error'));
      return;
    }

    let targetConvId = activeConvId;
    if (!targetConvId) {
      try {
        const { conversation, evicted_title } = await createConversation();
        targetConvId = conversation.id;
        setActiveConvId(targetConvId);
        if (evicted_title) {
          showInlineNotice(`Removed oldest chat "${evicted_title}" (30-chat limit)`);
        }
      } catch {
        targetConvId = '__draft__';
      }
    }

    const reqId = (reqIdByConvRef.current[targetConvId] || 0) + 1;
    reqIdByConvRef.current[targetConvId] = reqId;
    const now = Date.now();
    const userId = `u-${now}`;
    const assistantId = `a-${now}-${Math.random().toString(36).slice(2, 6)}`;

    const prevMsgs = messagesByConv[targetConvId] || [];
    const historyPayload = prevMsgs
      .filter((m) => !m.error && m.loaderStatus !== 'working' && m.kind !== 'indexing')
      .slice(-6)
      .map((m) => ({
        role: m.role,
        content: m.content,
        tool_calls: m.toolCalls,
        sources: m.sources,
      }));

    setMessagesByConv((prev) => ({
      ...prev,
      [targetConvId!]: appendPendingChatTurn(prev[targetConvId!] || [], q, userId, assistantId),
    }));
    if (questionText === input) {
      setInput('');
    }
    setPendingByConv((prev) => ({ ...prev, [targetConvId!]: true }));
    beginRequest();
    await runRequestForAssistantId(q, assistantId, targetConvId, reqId, historyPayload);
  };

  const linkifyDocIds = (children: React.ReactNode): React.ReactNode => {
    return React.Children.map(children, (child) => {
      if (typeof child === 'string') {
        const parts = child.split(/(\bDOC-\d{4}\b)/g);
        if (parts.length === 1) return child;
        return parts.map((part, i) =>
          /^DOC-\d{4}$/.test(part) ? (
            <button
              key={i}
              type="button"
              className="chat-doc-link"
              onClick={() => onSelectDocId(part)}
              title={`Open ${part}`}
            >
              {part}
            </button>
          ) : (
            <React.Fragment key={i}>{part}</React.Fragment>
          )
        );
      }
      return child;
    });
  };

  const renderMessageLoader = (msg: ChatMessage) => {
    if (msg.kind === 'indexing') {
      return (
        <div className="chat-system-row">
          <span className="chat-indexing-text">
            I'm indexing {msg.total ?? 0} invoices...
          </span>
        </div>
      );
    }

    if (msg.loaderStatus === 'done') {
      return (
        <div className="chat-msg-loader is-done" aria-hidden="true" />
      );
    }

    if (msg.loaderStatus) {
      const label =
        msg.loaderStatus === 'working'
          ? getWorkingLoaderLabel(isSlowPending)
          : 'Thinking';
      return (
        <div className={`chat-msg-loader${msg.content ? ' has-content' : ''}`}>
          <LatticeLoader
            status={msg.loaderStatus}
            grid={3}
            pattern="orbit"
            shape="square"
            cellSize={5}
            gap={2}
            fontSize={13}
            glow={false}
            showTimer={false}
            label={label}
            doneLabel=""
            errorLabel="Stopped"
            doneColor="var(--ok-fg)"
            errorColor={msg.complete === false ? 'var(--warn-fg)' : 'var(--err-fg)'}
          />
        </div>
      );
    }

    return null;
  };

  const groupedConvs = useMemo(
    () => groupConversationsByRecency(conversations, historySearch),
    [conversations, historySearch]
  );
  const flatFilteredConvs = useMemo(
    () => [...groupedConvs.Today, ...groupedConvs.Yesterday, ...groupedConvs.Earlier],
    [groupedConvs]
  );

  const statusCountsLine = workspaceMeta
    ? `${workspaceMeta.validCount} ${workspaceMeta.validCount === 1 ? 'invoice' : 'invoices'} · ${workspaceMeta.rejectedCount} rejected`
    : undefined;

  const handleChipAction = (chip: SuggestionChip) => {
    if (chip.action === 'open_doc' && chip.doc_id) {
      onSelectDocId(chip.doc_id);
      return;
    }
    void sendQuestion(chip.prompt);
  };

  const activeStartChips: SuggestionChip[] = (
    suggestions?.start_chips && suggestions.start_chips.length > 0
      ? suggestions.start_chips
      : starterPrompts.slice(0, 3).map((p) => ({ label: p, prompt: p }))
  ).slice(0, 3);

  return (
    <div className="ask-panel" hidden={!isActive}>
      <div className="ask-panel-head">
        {panelView === 'history' || panelView === 'memory' ? (
          <div className="ask-history-head">
            <button
              type="button"
              className="icon-btn"
              aria-label={panelView === 'memory' ? 'Back to chats' : 'Back to chat'}
              title={panelView === 'memory' ? 'Back to chats' : 'Back to chat'}
              onClick={() => setPanelView(panelView === 'memory' ? 'history' : 'chat')}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M10 3.5L5.5 8 10 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <h3 className="ask-panel-title">
              {panelView === 'memory' ? 'What Arc remembers' : 'Chats'}
            </h3>
          </div>
        ) : (
          <div className="arc-header-row">
            <Arc state={arcState} size="header" className="arc-header-28" />
            <div className="arc-header-text">
              <div className="arc-header-top">
                <div className="arc-title-group">
                  <h3 className="ask-panel-title">Arc</h3>
                  {statusCountsLine && <span className="arc-header-counts">{statusCountsLine}</span>}
                </div>
                <div className="arc-header-actions">
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label="New chat"
                    title={messages.length === 0 ? 'Current chat is empty' : 'New chat'}
                    disabled={messages.length === 0 || isLoading}
                    onClick={() => void handleNewChat()}
                  >
                    <svg viewBox="0 0 16 16" aria-hidden="true">
                      <path d="M8 3.5v9M3.5 8h9" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                    </svg>
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label="Chats"
                    title="Chats"
                    onClick={() => {
                      setPanelView('history');
                      setFocusedConvIdx(0);
                      void refreshConversations();
                    }}
                  >
                    <svg viewBox="0 0 16 16" aria-hidden="true">
                      <circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
                      <path d="M8 5v3.2l2.1 1.2" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                    </svg>
                  </button>
                </div>
              </div>
              <ArcStatus
                status={lastOutcome}
                onOpenDocId={onSelectDocId}
                onShowReview={() => onShowQueueTab?.('NEEDS_REVIEW')}
                onRetry={() => {
                  const q = lastQuestion || input.trim();
                  if (q) void sendQuestion(q);
                }}
                canRetry={Boolean(lastQuestion || input.trim())}
              />
            </div>
          </div>
        )}
      </div>

      {noticeBanner && (
        <div className="ask-inline-notice" role="status" aria-live="polite">
          <span>{noticeBanner}</span>
        </div>
      )}

      {panelView === 'history' ? (
        <div
          className="ask-panel-body ask-history-body"
          onKeyDown={(e) => {
            if (editingConvId) return;
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault();
              setFocusedConvIdx((prev) => nextConversationNavIndex(prev, e.key, flatFilteredConvs.length));
            } else if (e.key === 'Enter' && focusedConvIdx >= 0 && flatFilteredConvs[focusedConvIdx]) {
              e.preventDefault();
              void handleOpenConversation(flatFilteredConvs[focusedConvIdx].id);
            } else if (e.key === 'F2' && focusedConvIdx >= 0 && flatFilteredConvs[focusedConvIdx]) {
              e.preventDefault();
              const target = flatFilteredConvs[focusedConvIdx];
              setEditingConvId(target.id);
              setEditingTitle(target.title);
            } else if (e.key === 'Delete' && focusedConvIdx >= 0 && flatFilteredConvs[focusedConvIdx]) {
              e.preventDefault();
              void handleDeleteConversation(flatFilteredConvs[focusedConvIdx]);
            }
          }}
        >
          <div className="ask-history-search-wrap">
            <input
              type="search"
              className="ask-history-search"
              placeholder="Search chats..."
              value={historySearch}
              onChange={(e) => setHistorySearch(e.target.value)}
              aria-label="Search chats"
            />
          </div>

          {historyLoading && conversations.length === 0 ? (
            <div className="ask-history-skeleton" aria-busy="true">
              <div className="skel-line" />
              <div className="skel-line" />
              <div className="skel-line" />
            </div>
          ) : historyError ? (
            <div className="chat-empty chat-system-card">
              <p className="chat-empty-desc">{historyError}</p>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => void refreshConversations()}>
                Retry
              </button>
            </div>
          ) : flatFilteredConvs.length === 0 ? (
            <div className="chat-empty chat-system-card">
              <p className="chat-empty-desc">
                {historySearch.trim()
                  ? `No chats match "${historySearch.trim()}".`
                  : 'No saved chats yet. Ask Arc a question to start one.'}
              </p>
            </div>
          ) : (
            <div className="ask-history-groups" role="listbox" aria-label="Saved chats">
              {(['Today', 'Yesterday', 'Earlier'] as const).map((groupLabel) => {
                const items = groupedConvs[groupLabel];
                if (items.length === 0) return null;
                return (
                  <div key={groupLabel} className="ask-history-group">
                    <div className="ask-history-group-label">{groupLabel}</div>
                    {items.map((c) => {
                      const flatIdx = flatFilteredConvs.findIndex((x) => x.id === c.id);
                      const isCurrent = c.id === activeConvId;
                      const isFocused = flatIdx === focusedConvIdx;
                      return (
                        <div
                          key={c.id}
                          role="option"
                          aria-selected={isCurrent}
                          tabIndex={0}
                          className={`ask-history-item${isCurrent ? ' is-active' : ''}${isFocused ? ' is-focused' : ''}`}
                          onClick={() => {
                            if (editingConvId !== c.id) void handleOpenConversation(c.id);
                          }}
                          onDoubleClick={() => {
                            setEditingConvId(c.id);
                            setEditingTitle(c.title);
                          }}
                          onFocus={() => setFocusedConvIdx(flatIdx)}
                        >
                          <div className="ask-history-item-main">
                            {editingConvId === c.id ? (
                              <input
                                type="text"
                                className="ask-history-rename-input"
                                value={editingTitle}
                                autoFocus
                                onChange={(e) => setEditingTitle(e.target.value)}
                                onClick={(e) => e.stopPropagation()}
                                onBlur={() => void handleCommitRename(c.id)}
                                onKeyDown={(e) => {
                                  if (e.key === 'Enter') {
                                    e.preventDefault();
                                    void handleCommitRename(c.id);
                                  } else if (e.key === 'Escape') {
                                    e.preventDefault();
                                    setEditingConvId(null);
                                  }
                                }}
                              />
                            ) : (
                              <div className="ask-history-item-title">{c.title}</div>
                            )}
                            {c.preview && <div className="ask-history-item-preview">{c.preview}</div>}
                          </div>
                          <div className="ask-history-item-actions" onClick={(e) => e.stopPropagation()}>
                            <span className="ask-history-item-count">{c.message_count}</span>
                            <button
                              type="button"
                              className="icon-btn"
                              aria-label={`Delete ${c.title}`}
                              title="Delete chat (Delete)"
                              onClick={() => void handleDeleteConversation(c)}
                            >
                              <svg viewBox="0 0 16 16" aria-hidden="true">
                                <path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
                              </svg>
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                );
              })}
            </div>
          )}

          {undoDelete && (
            <div className="ask-undo-bar" role="status" aria-live="polite">
              <span>Deleted "{undoDelete.title}"</span>
              <button type="button" className="link" onClick={() => void handleUndoDelete()}>
                Undo
              </button>
            </div>
          )}
          <div className="ask-history-footer">
            <span>Chats are kept for 7 days of inactivity.</span>
            <button
              type="button"
              className="link ask-memory-link"
              onClick={() => {
                setPanelView('memory');
                void refreshMemory();
              }}
            >
              What Arc remembers
            </button>
          </div>
        </div>
      ) : panelView === 'memory' ? (
        <div className="ask-panel-body ask-memory-body">
          {memoryLoading && !usageMemory ? (
            <div className="ask-history-skeleton" aria-busy="true">
              <div className="skel-line" />
              <div className="skel-line" />
            </div>
          ) : (
            <>
              <div className="ask-memory-row">
                <div>
                  <div className="ask-memory-label">Personalization</div>
                  <div className="ask-memory-sub">
                    Adapt starter chips from your frequent questions and visits.
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={usageMemory?.personalization_enabled ?? true}
                  className={`ask-switch${(usageMemory?.personalization_enabled ?? true) ? ' is-on' : ''}`}
                  onClick={async () => {
                    const next = !(usageMemory?.personalization_enabled ?? true);
                    const saved = await setPersonalizationEnabled(next);
                    setUsageMemory((prev) => (prev ? { ...prev, personalization_enabled: saved } : prev));
                    void refreshSuggestions(activeConvId);
                  }}
                >
                  {(usageMemory?.personalization_enabled ?? true) ? 'On' : 'Off'}
                </button>
              </div>

              <div className="ask-memory-section">
                <div className="ask-memory-section-title">Top topics</div>
                {usageMemory?.top_intents?.length ? (
                  <div className="ask-pill-row">
                    {usageMemory.top_intents.map((t) => (
                      <span key={t.intent} className="ask-memory-tag">
                        {t.intent.replace('_', ' ')} ({t.count})
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="ask-memory-empty">No topics recorded yet.</p>
                )}
              </div>

              <div className="ask-memory-section">
                <div className="ask-memory-section-title">Frequent vendors &amp; categories</div>
                {usageMemory?.frequent_vendors?.length || usageMemory?.frequent_categories?.length ? (
                  <div className="ask-pill-row">
                    {usageMemory.frequent_vendors.map((v) => (
                      <span key={v.vendor} className="ask-memory-tag">{v.vendor}</span>
                    ))}
                    {usageMemory.frequent_categories.map((c) => (
                      <span key={c.category} className="ask-memory-tag">{c.category}</span>
                    ))}
                  </div>
                ) : (
                  <p className="ask-memory-empty">None recorded yet.</p>
                )}
              </div>

              <div className="ask-memory-section">
                <div className="ask-memory-section-title">Last visit</div>
                <p className="ask-memory-empty">
                  {usageMemory?.last_visit_at ? formatDisplayDate(usageMemory.last_visit_at) : 'Current session'}
                </p>
              </div>

              <p className="ask-memory-privacy">
                Stored for this browser's workspace and deleted after 7 days of inactivity.
              </p>

              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={async () => {
                  await clearUsageMemory();
                  await refreshMemory();
                  void refreshSuggestions(activeConvId);
                  showInlineNotice('Usage memory cleared');
                }}
              >
                Clear memory
              </button>
            </>
          )}
        </div>
      ) : (
      <div className="ask-panel-body" ref={scrollRef}>
        {messages.length === 0 ? (
          workspaceState === 'empty_workspace' ? (
            <div className="chat-empty chat-system-card">
              <Arc state={arcState} size="welcome" />
              <h4 className="chat-empty-title">Hi, I'm Arc.</h4>
              <p className="chat-empty-desc">
                I don't see any invoices yet. Import PDF or image invoices so I can check spend, taxes, and review items.
              </p>
              {onRequestImport && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={onRequestImport}
                >
                  Import Invoice
                </button>
              )}
            </div>
          ) : workspaceState === 'no_valid_invoices' ? (
            <div className="chat-empty chat-system-card">
              <Arc state={arcState} size="welcome" />
              <h4 className="chat-empty-title">I can't analyze any invoices right now.</h4>
              <p className="chat-empty-desc">
                {workspaceMeta?.rejectedCount ?? 0} rejected and {workspaceMeta?.duplicateCount ?? 0} duplicate invoices are excluded. Restore or review them first.
              </p>
              <div className="chat-system-actions">
                {onShowQueueTab && (
                  <>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => onShowQueueTab('REJECTED')}
                    >
                      View Rejected
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => onShowQueueTab('NEEDS_REVIEW')}
                    >
                      View Review
                    </button>
                  </>
                )}
              </div>
            </div>
          ) : (
            <div className="chat-empty chat-start-state">
              <div className="chat-start-greeting">
                <h4 className="chat-empty-title">Hi, I'm Arc.</h4>
                <p className="chat-welcome-line">
                  {workspaceMeta
                    ? `Ask anything about your ${workspaceMeta.validCount} ${workspaceMeta.validCount === 1 ? 'invoice' : 'invoices'}.`
                    : 'Ask anything about your invoices.'}
                </p>
              </div>

              {suggestions?.since_last_visit && (
                <div className="ask-delta-card">
                  <div className="ask-delta-title">Since your last visit</div>
                  <div className="ask-delta-body">
                    {suggestions.since_last_visit.invoice_delta !== 0 && (
                      <span>
                        {suggestions.since_last_visit.invoice_delta > 0 ? '+' : ''}
                        {suggestions.since_last_visit.invoice_delta} invoices
                      </span>
                    )}
                    {suggestions.since_last_visit.review_delta !== 0 && (
                      <span>
                        {suggestions.since_last_visit.review_delta > 0 ? '+' : ''}
                        {suggestions.since_last_visit.review_delta} needs review
                      </span>
                    )}
                    {suggestions.since_last_visit.mismatch_delta !== 0 && (
                      <span>
                        {suggestions.since_last_visit.mismatch_delta > 0 ? '+' : ''}
                        {suggestions.since_last_visit.mismatch_delta} mismatches
                      </span>
                    )}
                  </div>
                  {onShowQueueTab && suggestions.since_last_visit.needs_review_count > 0 && (
                    <button
                      type="button"
                      className="link ask-delta-action"
                      onClick={() => onShowQueueTab('NEEDS_REVIEW')}
                    >
                      Open Review
                    </button>
                  )}
                </div>
              )}

              {suggestions?.continue_chat && (
                <button
                  type="button"
                  className="ask-continue-row"
                  onClick={() => void handleOpenConversation(suggestions.continue_chat!.id)}
                >
                  <span className="ask-continue-label">Continue</span>
                  <span className="ask-continue-title">{suggestions.continue_chat.title}</span>
                </button>
              )}

              <div className="ask-try-block">
                <span className="ask-try-label">Try</span>
                <div className="ask-pill-row" role="group" aria-label="Suggested questions">
                  {activeStartChips.map((chip) => (
                    <button
                      key={chip.label}
                      type="button"
                      className="ask-pill-chip"
                      onClick={() => handleChipAction(chip)}
                    >
                      {chip.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )
        ) : (
          <div className="chat-messages">
            {messages.map((msg, msgIdx) => {
              const isLatestAssistant =
                msg.role === 'assistant' &&
                msgIdx === messages.length - 1 &&
                msg.loaderStatus !== 'working' &&
                !msg.error;
              return (
              <div
                key={msg.id}
                className={`chat-msg ${msg.role === 'user' ? 'user' : 'assistant'}${msg.error ? ' error' : ''}${msg.complete === false && !msg.error ? ' incomplete' : ''}`}
              >
                {msg.role === 'assistant' && renderMessageLoader(msg)}

                {msg.content && msg.kind !== 'indexing' && (
                  <div className="chat-msg-text">
                    {msg.role === 'assistant' && !msg.error ? (
                      <ReactMarkdown
                        remarkPlugins={[remarkGfm]}
                        components={{
                          p: ({ children }) => <p>{linkifyDocIds(children)}</p>,
                          li: ({ children }) => <li>{linkifyDocIds(children)}</li>,
                          strong: ({ children }) => <strong>{linkifyDocIds(children)}</strong>,
                        }}
                      >
                        {msg.content}
                      </ReactMarkdown>
                    ) : (
                      msg.content
                    )}
                  </div>
                )}

                {msg.role === 'assistant' && msg.kind === 'error' && msg.questionText && (
                  <div className="chat-system-actions">
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm chat-retry-btn"
                      disabled={isLoading}
                      onClick={() => void sendQuestion(msg.questionText!)}
                    >
                      Retry
                    </button>
                  </div>
                )}

                {msg.role === 'assistant' && (msg.kind === 'off_topic' || msg.kind === 'no_results') && (
                  <div className="chat-inline-starters" role="group" aria-label="Try asking">
                    {starterPrompts.slice(0, 2).map((prompt) => (
                      <button
                        key={prompt}
                        type="button"
                        className="chat-starter-chip"
                        disabled={isLoading}
                        onClick={() => void sendQuestion(prompt)}
                      >
                        {prompt}
                      </button>
                    ))}
                  </div>
                )}

                {msg.role === 'assistant' && msg.kind === 'no_valid_invoices' && onShowQueueTab && (
                  <div className="chat-system-actions">
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => onShowQueueTab('REJECTED')}
                    >
                      View Rejected
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => onShowQueueTab('NEEDS_REVIEW')}
                    >
                      View Review
                    </button>
                  </div>
                )}

                {msg.role === 'assistant' && msg.kind === 'empty_workspace' && onRequestImport && (
                  <div className="chat-system-actions">
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={onRequestImport}
                    >
                      Import Invoice
                    </button>
                  </div>
                )}

                {msg.role === 'assistant' && msg.invoiceCard && (
                  <ChatInvoiceCard card={msg.invoiceCard} onSelectDocId={onSelectDocId} />
                )}

                {msg.role === 'assistant' && msg.report && (
                  <AuditReport report={msg.report} onSelectDocId={onSelectDocId} />
                )}

                {msg.role === 'assistant' && shouldShowTrailingTable(msg) && (
                  <ChatRowsTable
                    rows={msg.rows!}
                    rowsTotals={msg.rowsTotals}
                    onSelectDocId={onSelectDocId}
                  />
                )}

                {msg.role === 'assistant' && shouldShowSourcesRow(msg) && (
                  <div className="chat-sources">
                    <span className="chat-sources-label">Sources:</span>
                    {msg.sources!.map((docId) => (
                      <button
                        key={docId}
                        type="button"
                        className="chat-doc-link"
                        onClick={() => onSelectDocId(docId)}
                      >
                        {docId}
                      </button>
                    ))}
                  </div>
                )}

                {msg.role === 'assistant' && msg.toolCalls && msg.toolCalls.length > 0 && (
                  <details className="chat-details">
                    <summary>How this was answered</summary>
                    <ul className="chat-tool-list">
                      {msg.toolCalls.map((tc, i) => (
                        <li key={i}>
                          <code>{tc.name}</code>
                          <span>({JSON.stringify(tc.args)})</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                {isLatestAssistant && followups.length > 0 && (
                  <div className="ask-pill-row ask-followups-row" role="group" aria-label="Follow-up suggestions">
                    {followups.slice(0, 3).map((chip) => (
                      <button
                        key={chip.label}
                        type="button"
                        className="ask-pill-chip"
                        disabled={isLoading}
                        onClick={() => handleChipAction(chip)}
                      >
                        {chip.label}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              );
            })}
          </div>
        )}
      </div>
      )}

      {panelView === 'chat' && (
      <form
        className="ask-panel-foot"
        onSubmit={(e) => {
          e.preventDefault();
          void sendQuestion(input);
        }}
      >
        <div className="chat-input-wrap">
          <textarea
            ref={inputRef}
            rows={1}
            className="chat-input chat-textarea"
            placeholder={isEmptyWorkspace ? 'Import an invoice to start asking' : 'Ask Arc about your invoices'}
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              if (e.target.value !== '') setRecallIdx(-1);
            }}
            onFocus={() => setIsFocused(true)}
            onBlur={() => setIsFocused(false)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                void sendQuestion(input);
              } else if (e.key === 'ArrowUp' && (!input || recallIdx >= 0) && recentQuestions.length > 0) {
                e.preventDefault();
                const nextIdx = recallIdx < 0 ? recentQuestions.length - 1 : Math.max(0, recallIdx - 1);
                setRecallIdx(nextIdx);
                setInput(recentQuestions[nextIdx]);
              } else if (e.key === 'ArrowDown' && recallIdx >= 0) {
                e.preventDefault();
                if (recallIdx >= recentQuestions.length - 1) {
                  setRecallIdx(-1);
                  setInput('');
                } else {
                  const nextIdx = recallIdx + 1;
                  setRecallIdx(nextIdx);
                  setInput(recentQuestions[nextIdx]);
                }
              }
            }}
            disabled={isLoading || isEmptyWorkspace}
            aria-label="Question about invoices"
          />
          {charState.showCounter && (
            <span
              className={`chat-char-count${charState.isOverLimit ? ' over' : ''}`}
              aria-live="polite"
            >
              {charState.length}/{MAX_QUESTION_CHARS}
            </span>
          )}
        </div>
        {isLoading ? (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => {
              const cid = currentKey;
              reqIdByConvRef.current[cid] = (reqIdByConvRef.current[cid] || 0) + 1;
              abortByConvRef.current[cid]?.abort();
              cancelRequest();
              setPendingByConv((prev) => ({ ...prev, [cid]: false }));
            }}
          >
            Stop
          </button>
        ) : (
          <button
            type="submit"
            className="btn btn-primary btn-sm"
            disabled={isEmptyWorkspace || !input.trim() || charState.isOverLimit}
          >
            Ask
          </button>
        )}
      </form>
      )}
    </div>
  );
};
