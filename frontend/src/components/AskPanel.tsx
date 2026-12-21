import React, { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ChatMessage, ChatRow } from '../types';
import { askInvoices } from '../api/client';
import { formatDisplayDate, formatMoney } from '../utils/format';
import {
  appendPendingChatTurn,
  failPendingChatMessage,
  getVisibleChatRows,
  resolvePendingChatMessage,
  shouldShowSourcesRow,
} from '../utils/askPanel';
import LatticeLoader from './LatticeLoader';

const STARTER_PROMPTS = [
  'Total spend by category',
  'What still needs review?',
  'Show GST mismatches',
  'Which invoices mention a late fee?',
];

interface AskPanelProps {
  isActive: boolean;
  onSelectDocId: (docId: string) => void;
}

const ChatRowsTable: React.FC<{
  rows: ChatRow[];
  onSelectDocId: (docId: string) => void;
}> = ({ rows, onSelectDocId }) => {
  const [showAll, setShowAll] = useState(false);
  const { visibleRows, totalCount, hasMore } = getVisibleChatRows(rows, showAll);

  return (
    <div className="chat-table-wrap">
      <table className="chat-table">
        <thead>
          <tr>
            <th>Doc ID</th>
            <th>Vendor</th>
            <th className="chat-table-date-col">Date</th>
            <th className="num">Total</th>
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
              <td className="chat-table-vendor" title={r.vendor}>
                {r.vendor}
              </td>
              <td className="chat-table-date">{formatDisplayDate(r.date)}</td>
              <td className="num">{formatMoney(r.total, r.currency)}</td>
            </tr>
          ))}
        </tbody>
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

export const AskPanel: React.FC<AskPanelProps> = ({ isActive, onSelectDocId }) => {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (isActive) {
      const t = setTimeout(() => inputRef.current?.focus(), 40);
      return () => clearTimeout(t);
    }
  }, [isActive]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, isLoading]);

  const sendQuestion = async (questionText: string) => {
    const q = questionText.trim();
    if (!q || isLoading) return;

    const now = Date.now();
    const userId = `u-${now}`;
    const assistantId = `a-${now}-${Math.random().toString(36).slice(2, 6)}`;

    const historyPayload = messages
      .filter((m) => !m.error && m.loaderStatus !== 'working')
      .slice(-6)
      .map((m) => ({ role: m.role, content: m.content }));

    setMessages((prev) => appendPendingChatTurn(prev, q, userId, assistantId));
    setInput('');
    setIsLoading(true);

    try {
      const res = await askInvoices(q, historyPayload);
      setMessages((prev) => resolvePendingChatMessage(prev, assistantId, res));
    } catch (err: any) {
      const detail =
        err?.response?.data?.detail ||
        err?.message ||
        'Could not complete the request.';
      setMessages((prev) => failPendingChatMessage(prev, assistantId, detail));
    } finally {
      setIsLoading(false);
    }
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

  return (
    <div className="ask-panel" hidden={!isActive}>
      <div className="ask-panel-head">
        <h3 className="ask-panel-title">Ask your invoices</h3>
      </div>

      <div className="ask-panel-body" ref={scrollRef}>
        {messages.length === 0 ? (
          <div className="chat-empty">
            <p className="chat-empty-desc">
              Ask about spend totals, tax breakdowns, review exceptions, or invoice wording.
            </p>
            <div className="chat-starters" role="group" aria-label="Suggested questions">
              {STARTER_PROMPTS.map((prompt) => (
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
        ) : (
          <div className="chat-messages">
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`chat-msg ${msg.role === 'user' ? 'user' : 'assistant'}${msg.error ? ' error' : ''}${msg.complete === false && !msg.error ? ' incomplete' : ''}`}
              >
                {msg.role === 'assistant' && msg.loaderStatus && (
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
                      showTimer
                      label="Thinking"
                      doneLabel="Done in"
                      errorLabel={msg.complete === false ? 'Stopped after' : 'Failed after'}
                      doneColor="var(--ok-fg)"
                      errorColor={msg.complete === false ? 'var(--warn-fg)' : 'var(--err-fg)'}
                    />
                  </div>
                )}

                {msg.content && (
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

                {msg.role === 'assistant' && msg.complete !== false && !msg.error && msg.rows && msg.rows.length > 0 && (
                  <ChatRowsTable rows={msg.rows} onSelectDocId={onSelectDocId} />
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
        <input
          ref={inputRef}
          type="text"
          className="chat-input"
          placeholder="Ask a question about your invoices..."
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={isLoading}
          aria-label="Question about invoices"
        />
        <button
          type="submit"
          className="btn btn-primary btn-sm"
          disabled={isLoading || !input.trim()}
        >
          Ask
        </button>
      </form>
    </div>
  );
};
