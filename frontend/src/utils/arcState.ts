import { useCallback, useEffect, useRef, useState } from 'react';
import type { ChatOutcome, ChatResponse } from '../types';

export type ArcState =
  | 'ready'
  | 'listening'
  | 'checking'
  | 'matched'
  | 'review'
  | 'offline';

export type ArcSize = 'launcher' | 'header' | 'welcome';

export const ARC_CHECKING_DELAY_MS = 250;

export interface ArcStatusInfo {
  type: 'idle' | 'working' | 'matched' | 'review' | 'offline' | 'back_online' | 'error';
  text: string;
  announcement: string;
  docIds?: string[];
  kind?: string;
}

export interface ArcDerivationInput {
  isOnline: boolean;
  wasOffline: boolean;
  isCheckingPastThreshold: boolean;
  isFocused: boolean;
  lastOutcome: ArcStatusInfo;
}

/**
 * Pure state machine derivation for Arc.
 * Priority: offline -> checking (>250ms) -> outcome (matched/review) -> listening (focused) -> ready.
 */
export function deriveArcState(input: ArcDerivationInput): ArcState {
  if (!input.isOnline) return 'offline';
  if (input.isCheckingPastThreshold) return 'checking';
  if (input.lastOutcome.type === 'matched' && !input.isFocused) return 'matched';
  if (input.lastOutcome.type === 'review' && !input.isFocused) return 'review';
  if (input.isFocused) return 'listening';
  return 'ready';
}

/**
 * Derive an Arc outcome strictly from structured backend outcome / tool results (never from model prose).
 */
export function deriveArcOutcome(res: ChatResponse | null | undefined): ArcStatusInfo {
  if (!res) {
    return { type: 'idle', text: '', announcement: '' };
  }

  if (res.kind === 'error' || res.complete === false) {
    const msg = res.answer || 'Request failed. Click Retry to try again.';
    return {
      type: 'error',
      text: msg,
      announcement: msg,
    };
  }

  const outcome: ChatOutcome | null | undefined = res.outcome;
  if (outcome && outcome.type === 'matched' && outcome.count > 0) {
    const fieldsText = outcome.fields.length > 0 ? outcome.fields.join(' and ') : 'line items and totals';
    const text = `Line items match ${fieldsText.replace('line_items and ', '')} on all ${outcome.count} ${outcome.count === 1 ? 'invoice' : 'invoices'}.`;
    return {
      type: 'matched',
      text,
      announcement: text,
      docIds: outcome.doc_ids,
    };
  }

  if (outcome && outcome.type === 'review' && outcome.count > 0) {
    const firstIds = (outcome.doc_ids || []).slice(0, 3).join(', ');
    const kindLabel = outcome.kind ? outcome.kind.replace(/_/g, ' ') : 'discrepancy';
    const text = `${outcome.count} ${outcome.count === 1 ? 'invoice' : 'invoices'} flagged (${kindLabel})${firstIds ? `: ${firstIds}` : ''}.`;
    return {
      type: 'review',
      text,
      announcement: text,
      docIds: outcome.doc_ids,
      kind: outcome.kind,
    };
  }

  return { type: 'idle', text: '', announcement: '' };
}

/**
 * Detect network-level fetch failures (offline/connection drop), distinct from HTTP 4xx/5xx responses.
 */
export function isNetworkOfflineError(err: any, navigatorOnLine = true): boolean {
  if (!navigatorOnLine) return true;
  if (!err) return false;
  if (err.code === 'ERR_CANCELED' || err.name === 'CanceledError' || err.name === 'AbortError') {
    return false;
  }
  // Axios sets err.response when the server actually responded with an HTTP status (4xx/5xx)
  if (err.response) return false;
  const msg = String(err.message || '').toLowerCase();
  return (
    err.code === 'ERR_NETWORK' ||
    msg.includes('network error') ||
    msg.includes('failed to fetch') ||
    msg.includes('networkerror')
  );
}

export function useArcState(initialOnline?: boolean) {
  const [isOnline, setIsOnline] = useState<boolean>(() =>
    typeof initialOnline === 'boolean'
      ? initialOnline
      : typeof navigator !== 'undefined'
      ? navigator.onLine
      : true
  );
  const [wasOffline, setWasOffline] = useState(false);
  const [isFocused, setIsFocused] = useState(false);
  const [isCheckingPastThreshold, setIsCheckingPastThreshold] = useState(false);
  const [lastOutcome, setLastOutcome] = useState<ArcStatusInfo>({
    type: 'idle',
    text: '',
    announcement: '',
  });
  const [forcedState, setForcedState] = useState<ArcState | null>(null);

  const checkingTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearCheckingTimer = useCallback(() => {
    if (checkingTimerRef.current) {
      clearTimeout(checkingTimerRef.current);
      checkingTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    const handleOnline = () => {
      setIsOnline(true);
      setWasOffline((prevOffline) => {
        if (prevOffline) {
          setLastOutcome({
            type: 'back_online',
            text: "I'm back online.",
            announcement: "I'm back online. Click Retry to resend your question.",
          });
        }
        return false;
      });
    };
    const handleOffline = () => {
      setIsOnline(false);
      setWasOffline(true);
      clearCheckingTimer();
      setIsCheckingPastThreshold(false);
      setLastOutcome({
        type: 'offline',
        text: "I'm offline right now. Your draft is saved.",
        announcement: "I'm offline right now. Your draft is saved.",
      });
    };

    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
      clearCheckingTimer();
    };
  }, [clearCheckingTimer]);

  const beginRequest = useCallback(() => {
    clearCheckingTimer();
    setIsCheckingPastThreshold(false);
    setLastOutcome({ type: 'working', text: 'Working', announcement: '' });
    checkingTimerRef.current = setTimeout(() => {
      setIsCheckingPastThreshold(true);
    }, ARC_CHECKING_DELAY_MS);
  }, [clearCheckingTimer]);

  const completeRequest = useCallback(
    (res: ChatResponse) => {
      clearCheckingTimer();
      setIsCheckingPastThreshold(false);
      setLastOutcome(deriveArcOutcome(res));
    },
    [clearCheckingTimer]
  );

  const failRequest = useCallback(
    (err: any) => {
      clearCheckingTimer();
      setIsCheckingPastThreshold(false);
      const navOnline = typeof navigator !== 'undefined' ? navigator.onLine : true;
      if (isNetworkOfflineError(err, navOnline)) {
        setIsOnline(false);
        setWasOffline(true);
        setLastOutcome({
          type: 'offline',
          text: "I'm offline right now. Your draft is saved.",
          announcement: "I'm offline right now. Your draft is saved.",
        });
      } else {
        const msg =
          err?.response?.data?.detail ||
          err?.message ||
          'Server error. Click Retry to try again.';
        setLastOutcome({
          type: 'error',
          text: msg,
          announcement: msg,
        });
      }
    },
    [clearCheckingTimer]
  );

  const cancelRequest = useCallback(() => {
    clearCheckingTimer();
    setIsCheckingPastThreshold(false);
    setLastOutcome({ type: 'idle', text: '', announcement: '' });
  }, [clearCheckingTimer]);

  const resetConversation = useCallback(() => {
    clearCheckingTimer();
    setIsCheckingPastThreshold(false);
    setLastOutcome({ type: 'idle', text: '', announcement: '' });
  }, [clearCheckingTimer]);

  const arcState: ArcState =
    forcedState ??
    deriveArcState({
      isOnline,
      wasOffline,
      isCheckingPastThreshold,
      isFocused,
      lastOutcome,
    });

  return {
    arcState,
    isOnline,
    wasOffline,
    lastOutcome,
    setIsFocused,
    beginRequest,
    completeRequest,
    failRequest,
    cancelRequest,
    resetConversation,
    setForcedState,
  };
}
