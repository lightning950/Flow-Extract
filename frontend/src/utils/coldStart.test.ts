import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  COLD_START_DELAYS_MS,
  isColdStartError,
  runWithColdStartRetry,
} from './coldStart.ts';

describe('coldStart retry utilities', () => {
  it('distinguishes cold-start gateway/network errors from offline and 4xx/500 errors', () => {
    assert.equal(isColdStartError({ response: { status: 503 } }, true), true);
    assert.equal(isColdStartError({ response: { status: 502 } }, true), true);
    assert.equal(isColdStartError({ code: 'ECONNABORTED', message: 'timeout' }, true), true);
    assert.equal(isColdStartError({ code: 'ERR_NETWORK', message: 'Network Error' }, true), true);

    assert.equal(isColdStartError({ response: { status: 503 } }, false), false);
    assert.equal(isColdStartError({ response: { status: 500 } }, true), false);
    assert.equal(isColdStartError({ response: { status: 400 } }, true), false);
  });

  it('retries with backoff on 503/network cold-start until server responds', async () => {
    let calls = 0;
    const sleeps: number[] = [];
    const wakingCalls: number[] = [];

    const res = await runWithColdStartRetry(
      async () => {
        calls += 1;
        if (calls < 3) {
          throw { response: { status: 503 } };
        }
        return 'ok';
      },
      {
        delaysMs: [100, 200, 400],
        sleepFn: async (ms) => {
          sleeps.push(ms);
        },
        onWakingUp: (attempt) => wakingCalls.push(attempt),
      }
    );

    assert.equal(res, 'ok');
    assert.equal(calls, 3);
    assert.deepEqual(sleeps, [100, 200]);
    assert.deepEqual(wakingCalls, [1, 2]);
  });

  it('stops immediately on non-cold-start 500 error without retrying', async () => {
    let calls = 0;
    await assert.rejects(
      runWithColdStartRetry(
        async () => {
          calls += 1;
          throw { response: { status: 500 } };
        },
        { delaysMs: [100, 200], sleepFn: async () => {} }
      )
    );
    assert.equal(calls, 1);
  });

  it('total default backoff schedule covers ~90 seconds', () => {
    const totalMs = COLD_START_DELAYS_MS.reduce((a, b) => a + b, 0);
    assert.ok(totalMs >= 85000 && totalMs <= 95000);
  });
});
