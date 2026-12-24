import React, { useEffect, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ChatMessage, ChatRow, ChatRowsTotals } from '../types';
import { askInvoicesStream, clearChatHistory, fetchChatHistory } from '../api/client';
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
  resolvePendingChatMessage,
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
  workspaceMeta?: AskWorkspaceMeta;
  onRequestImport?: () => void;
  onShowQueueTab?: (tab: 'REJECTED' | 'NEEDS_REVIEW') => void;
  onAnswerArrived?: () => void;
}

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

export const AskPanel: React.FC<AskPanelProps> = ({
  isActive,
  onSelectDocId,
  workspaceMeta,
  onRequestImport,
  onShowQueueTab,
  onAnswerArrived,
}) => {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isSlowPending, setIsSlowPending] = useState(false);
  const [lastQuestion, setLastQuestion] = useState<string | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef(0);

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

  useEffect(() => {
    let cancelled = false;
    fetchChatHistory()
      .then((hist) => {
        if (cancelled || !hist || hist.length === 0) return;
        const mapped: ChatMessage[] = hist.map((m) => ({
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
          loaderStatus: m.role === 'assistant' ? 'done' : undefined,
        }));
        setMessages(mapped);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    return () => {
      if (retryTimerRef.current) clearTimeout(retryTimerRef.current);
      abortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (isActive && !isEmptyWorkspace) {
      const t = setTimeout(() => inputRef.current?.focus(), 40);
      return () => clearTimeout(t);
    }
  }, [isActive, isEmptyWorkspace]);

  useEffect(() => {
    if (!isLoading) {
      setIsSlowPending(false);
      return;
    }
    const t = setTimeout(() => setIsSlowPending(true), SLOW_PENDING_THRESHOLD_MS);
    return () => clearTimeout(t);
  }, [isLoading]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, isLoading]);

  const runRequestForAssistantId = async (
    q: string,
    assistantId: string,
    reqId: number,
    historyPayload: Array<{ role: 'user' | 'assistant'; content: string }>
  ) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const res = await askInvoicesStream(
        q,
        historyPayload,
        {
          onData: (dataPayload) => {
            if (reqId !== requestIdRef.current || controller.signal.aborted) return;
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      rows: dataPayload.report ? [] : (dataPayload.rows || []),
                      rowsTotals: dataPayload.report ? null : (dataPayload.rows_totals ?? null),
                      report: dataPayload.report ?? null,
                    }
                  : m
              )
            );
          },
          onDelta: (partialText) => {
            if (reqId !== requestIdRef.current || controller.signal.aborted) return;
            setMessages((prev) =>
              prev.map((m) => (m.id === assistantId ? { ...m, content: partialText } : m))
            );
          },
        },
        controller.signal
      );
      if (reqId !== requestIdRef.current || controller.signal.aborted) return;

      setMessages((prev) => resolvePendingChatMessage(prev, assistantId, res, q));
      if (res.kind === 'indexing') {
        retryTimerRef.current = setTimeout(() => {
          void runRequestForAssistantId(q, assistantId, reqId, historyPayload);
        }, 1200);
        return;
      }
      completeRequest(res);
      onAnswerArrived?.();
      setIsLoading(false);
    } catch (err: any) {
      if (reqId !== requestIdRef.current || controller.signal.aborted) return;
      const navOnline = typeof navigator !== 'undefined' ? navigator.onLine : true;
      const offline = isNetworkOfflineError(err, navOnline);
      const detail = offline
        ? "I'm offline right now. Your draft and question are saved."
        : err?.response?.data?.detail ||
          err?.message ||
          "I couldn't complete that request. Click Retry to try again.";
      failRequest(err);
      setMessages((prev) => failPendingChatMessage(prev, assistantId, detail, q));
      setIsLoading(false);
    }
  };

  const sendQuestion = async (questionText: string) => {
    const q = questionText.trim();
    if (!q || isLoading || isEmptyWorkspace || q.length > MAX_QUESTION_CHARS) return;

    setLastQuestion(q);

    // If currently offline, preserve draft and show offline state without firing a request
    if (!isOnline) {
      failRequest(new Error('Network Error'));
      return;
    }

    const reqId = ++requestIdRef.current;
    const now = Date.now();
    const userId = `u-${now}`;
    const assistantId = `a-${now}-${Math.random().toString(36).slice(2, 6)}`;

    const historyPayload = messages
      .filter((m) => !m.error && m.loaderStatus !== 'working' && m.kind !== 'indexing')
      .slice(-6)
      .map((m) => ({ role: m.role, content: m.content }));

    setMessages((prev) => appendPendingChatTurn(prev, q, userId, assistantId));
    if (questionText === input) {
      setInput('');
    }
    setIsLoading(true);
    beginRequest();
    await runRequestForAssistantId(q, assistantId, reqId, historyPayload);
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

  return (
    <div className="ask-panel" hidden={!isActive}>
      <div className="ask-panel-head">
        <div className="arc-header-row">
          <Arc state={arcState} size="header" />
          <div className="arc-header-text">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <h3 className="ask-panel-title">Arc</h3>
              {messages.length > 0 && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setMessages([]);
                    void clearChatHistory().catch(() => {});
                  }}
                >
                  Clear
                </button>
              )}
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
      </div>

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
            <div className="chat-empty">
              <div className="chat-welcome-hero">
                <Arc state={arcState} size="welcome" interactive />
                <h4 className="chat-empty-title">Hi, I'm Arc.</h4>
                <p className="chat-welcome-line">
                  {workspaceMeta
                    ? `Ask anything about your ${workspaceMeta.validCount} ${workspaceMeta.validCount === 1 ? 'invoice' : 'invoices'}`
                    : 'Ask anything about your invoices'}
                </p>
              </div>
              <div className="chat-starters" role="group" aria-label="Suggested questions">
                {starterPrompts.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    className="chat-starter-btn"
                    onClick={() => void sendQuestion(prompt)}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )
        ) : (
          <div className="chat-messages">
            {messages.map((msg) => (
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
              </div>
            ))}
          </div>
        )}
      </div>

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
            onChange={(e) => setInput(e.target.value)}
            onFocus={() => setIsFocused(true)}
            onBlur={() => setIsFocused(false)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                void sendQuestion(input);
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
              requestIdRef.current++;
              abortRef.current?.abort();
              cancelRequest();
              setIsLoading(false);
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
    </div>
  );
};
