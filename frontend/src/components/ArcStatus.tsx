import React from 'react';
import type { ArcStatusInfo } from '../utils/arcState';

interface ArcStatusProps {
  status: ArcStatusInfo;
  onOpenDocId?: (docId: string) => void;
  onShowReview?: () => void;
  onRetry?: () => void;
  canRetry?: boolean;
}

export const ArcStatus: React.FC<ArcStatusProps> = ({
  status,
  onOpenDocId,
  onShowReview,
  onRetry,
  canRetry = false,
}) => {
  const showVisible = status.type !== 'idle' && Boolean(status.text);
  const firstDocId = status.docIds && status.docIds.length > 0 ? status.docIds[0] : null;

  return (
    <div className="arc-status-wrap">
      <div
        className={`arc-status-line arc-status-${status.type}`}
        title={status.text || undefined}
      >
        {showVisible ? (
          <>
            {status.type === 'matched' && (
              <svg
                className="arc-status-icon"
                viewBox="0 0 16 16"
                width="13"
                height="13"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                aria-hidden="true"
              >
                <path d="M3.5 8.5l3 3 6-7" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            )}
            {status.type === 'review' && (
              <svg
                className="arc-status-icon"
                viewBox="0 0 16 16"
                width="13"
                height="13"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                aria-hidden="true"
              >
                <path d="M8 2.2l6 10.6H2z" strokeLinejoin="round" />
                <path d="M8 6.5v3" strokeLinecap="round" />
                <circle cx="8" cy="11.3" r=".85" fill="currentColor" />
              </svg>
            )}
            <span className="arc-status-text">{status.text}</span>
            {status.type === 'review' && firstDocId && onOpenDocId && (
              <button
                type="button"
                className="link arc-status-action"
                onClick={() => onOpenDocId(firstDocId)}
              >
                Open {firstDocId}
              </button>
            )}
            {status.type === 'review' && !firstDocId && onShowReview && (
              <button
                type="button"
                className="link arc-status-action"
                onClick={onShowReview}
              >
                View Review
              </button>
            )}
            {(status.type === 'back_online' || status.type === 'error') && canRetry && onRetry && (
              <button
                type="button"
                className="link arc-status-action"
                onClick={onRetry}
              >
                Retry
              </button>
            )}
          </>
        ) : (
          <span className="arc-status-placeholder" aria-hidden="true">
            Ask about spend, taxes, or review checks
          </span>
        )}
      </div>

      {/* Single polite atomic live region announcing outcomes only (matched, review, offline, back online, error) */}
      <span className="sr-only" aria-live="polite" aria-atomic="true">
        {status.announcement}
      </span>
    </div>
  );
};
