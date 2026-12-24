import { describe, it, mock } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  ARC_CHECKING_DELAY_MS,
  deriveArcOutcome,
  deriveArcState,
  isNetworkOfflineError,
} from './arcState.ts';

describe('Arc state machine & outcome mapping', () => {
  it('derives ready, listening, checking, matched, review, offline in priority order', () => {
    const idle = { type: 'idle' as const, text: '', announcement: '' };

    assert.equal(
      deriveArcState({ isOnline: true, wasOffline: false, isCheckingPastThreshold: false, isFocused: false, lastOutcome: idle }),
      'ready'
    );
    assert.equal(
      deriveArcState({ isOnline: true, wasOffline: false, isCheckingPastThreshold: false, isFocused: true, lastOutcome: idle }),
      'listening'
    );
    assert.equal(
      deriveArcState({ isOnline: true, wasOffline: false, isCheckingPastThreshold: true, isFocused: true, lastOutcome: idle }),
      'checking'
    );
    assert.equal(
      deriveArcState({
        isOnline: true,
        wasOffline: false,
        isCheckingPastThreshold: false,
        isFocused: false,
        lastOutcome: { type: 'matched', text: 'Matched', announcement: 'Matched' },
      }),
      'matched'
    );
    assert.equal(
      deriveArcState({
        isOnline: true,
        wasOffline: false,
        isCheckingPastThreshold: false,
        isFocused: false,
        lastOutcome: { type: 'review', text: 'Review', announcement: 'Review' },
      }),
      'review'
    );
    assert.equal(
      deriveArcState({ isOnline: false, wasOffline: true, isCheckingPastThreshold: true, isFocused: true, lastOutcome: idle }),
      'offline'
    );
  });

  it('250ms checking threshold delays checking state using fake timers', () => {
    mock.timers.enable({ apis: ['setTimeout'] });
    try {
      let isCheckingPastThreshold = false;
      setTimeout(() => {
        isCheckingPastThreshold = true;
      }, ARC_CHECKING_DELAY_MS);

      mock.timers.tick(200);
      assert.equal(isCheckingPastThreshold, false);

      mock.timers.tick(50);
      assert.equal(isCheckingPastThreshold, true);
    } finally {
      mock.timers.reset();
    }
  });

  it('maps structured outcome: matched requires count > 0, review flags discrepancies, missing outcome is null/idle', () => {
    const matched = deriveArcOutcome({
      kind: 'answer',
      answer: 'All good.',
      tool_calls: [],
      sources: [],
      outcome: { type: 'matched', fields: ['line_items', 'subtotal', 'total'], count: 11, doc_ids: [] },
    });
    assert.equal(matched.type, 'matched');
    assert.ok(matched.text.includes('11 invoices'));

    const matchedZero = deriveArcOutcome({
      kind: 'answer',
      answer: 'Checked.',
      tool_calls: [],
      sources: [],
      outcome: { type: 'matched', fields: ['line_items'], count: 0, doc_ids: [] },
    });
    assert.equal(matchedZero.type, 'idle');

    const review = deriveArcOutcome({
      kind: 'answer',
      answer: 'Found mismatch.',
      tool_calls: [],
      sources: ['DOC-0002'],
      outcome: { type: 'review', fields: ['line_items'], count: 1, doc_ids: ['DOC-0002'], kind: 'line_item_mismatch' },
    });
    assert.equal(review.type, 'review');
    assert.ok(review.text.includes('DOC-0002'));

    const missingOutcome = deriveArcOutcome({
      kind: 'answer',
      answer: 'Total is 500.',
      tool_calls: [],
      sources: [],
    });
    assert.equal(missingOutcome.type, 'idle');
  });

  it('distinguishes network offline errors from HTTP server errors and aborted requests', () => {
    assert.equal(isNetworkOfflineError({ code: 'ERR_NETWORK', message: 'Network Error' }, true), true);
    assert.equal(isNetworkOfflineError(new Error('Failed to fetch'), false), true);

    // HTTP 5xx / 429 are server errors, never offline
    assert.equal(isNetworkOfflineError({ response: { status: 500 }, message: 'Request failed with status code 500' }, true), false);
    assert.equal(isNetworkOfflineError({ response: { status: 429 }, message: 'Too Many Requests' }, true), false);

    // Aborted / stale requests are not offline errors
    assert.equal(isNetworkOfflineError({ code: 'ERR_CANCELED', name: 'CanceledError' }, true), false);

    // kind: "error" from backend maps to error (avatar stays ready, not offline)
    const serverErr = deriveArcOutcome({
      kind: 'error',
      answer: 'Gemini rate limit reached.',
      tool_calls: [],
      sources: [],
      complete: false,
    });
    assert.equal(serverErr.type, 'error');
    assert.equal(
      deriveArcState({ isOnline: true, wasOffline: false, isCheckingPastThreshold: false, isFocused: false, lastOutcome: serverErr }),
      'ready'
    );
  });

  it('ignores stale responses when requestId advances or signal is aborted', () => {
    let activeReqId = 1;
    const controller = new AbortController();
    const isCurrent = (reqId: number, sig: AbortSignal) => reqId === activeReqId && !sig.aborted;

    assert.equal(isCurrent(1, controller.signal), true);
    activeReqId = 2; // newer request started
    assert.equal(isCurrent(1, controller.signal), false);

    controller.abort();
    assert.equal(isCurrent(2, controller.signal), false);
  });
});

describe('Arc assets, accessibility, and reduced-motion hygiene', () => {
  const frontendSrc = path.resolve(import.meta.dirname, '..');

  it('all runtime arc-poses webp assets exist and are under 40 KB, with no -full.png shipped', () => {
    const posesDir = path.join(frontendSrc, 'assets', 'arc-poses');
    const files = fs.readdirSync(posesDir);
    assert.equal(files.length, 18);
    for (const f of files) {
      assert.ok(f.endsWith('.webp'), `Expected webp only, found ${f}`);
      const stat = fs.statSync(path.join(posesDir, f));
      assert.ok(stat.size < 40 * 1024, `${f} exceeded 40 KB (${stat.size} bytes)`);
    }
  });

  it('no runtime code imports States.png, Views.png, Arc.png, or -full.png', () => {
    const checkFiles = [
      path.join(frontendSrc, 'components', 'Arc.tsx'),
      path.join(frontendSrc, 'components', 'AskPanel.tsx'),
      path.join(frontendSrc, 'components', 'TopNav.tsx'),
    ];
    for (const fp of checkFiles) {
      const content = fs.readFileSync(fp, 'utf-8');
      assert.equal(/States\.png|Views\.png|Arc\.png|-full\.png/.test(content), false, `Forbidden reference image in ${fp}`);
    }
  });

  it('Arc.tsx hides decorative img, TopNav has Open Arc chat label, ArcStatus has single live region, and reduced-motion disables animations', () => {
    const arcSrc = fs.readFileSync(path.join(frontendSrc, 'components', 'Arc.tsx'), 'utf-8');
    assert.ok(arcSrc.includes('alt=""'));
    assert.ok(arcSrc.includes('aria-hidden="true"'));

    const topNavSrc = fs.readFileSync(path.join(frontendSrc, 'components', 'TopNav.tsx'), 'utf-8');
    assert.ok(topNavSrc.includes('aria-label="Open Arc chat"'));

    const statusSrc = fs.readFileSync(path.join(frontendSrc, 'components', 'ArcStatus.tsx'), 'utf-8');
    const liveMatches = statusSrc.match(/aria-live="polite"/g) || [];
    assert.equal(liveMatches.length, 1);

    const cssSrc = fs.readFileSync(path.join(frontendSrc, 'styles', 'app.css'), 'utf-8');
    assert.ok(cssSrc.includes('@media (prefers-reduced-motion: reduce)'));
    assert.ok(cssSrc.includes('.arc-anim-ready'));
    assert.ok(cssSrc.includes('animation: none !important'));
  });
});
