import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  BulkUploadQueue,
  RateLimitHttpError,
  type BulkUploadState,
} from './uploadQueue.ts';

function fakeFile(name: string): File {
  return new File(['dummy'], name, { type: 'application/pdf' });
}

describe('BulkUploadQueue', () => {
  it('caps batch at 50 files and sets droppedNotice for extras', async () => {
    const files = Array.from({ length: 53 }, (_, i) => fakeFile(`inv_${i}.pdf`));
    const uploaded: string[] = [];

    const queue = new BulkUploadQueue({
      uploadFn: async (f) => {
        uploaded.push(f.name);
        return { id: f.name };
      },
      sleepFn: async () => {},
      staggerMs: 0,
    });

    await queue.start(files);
    const st = queue.getState();

    assert.equal(st.total, 50);
    assert.equal(st.done, 50);
    assert.equal(uploaded.length, 50);
    assert.ok(st.droppedNotice?.includes('50'));
  });

  it('never exceeds max concurrency of 2 and invokes onFileComplete per file', async () => {
    let active = 0;
    let maxSeen = 0;
    const completed: string[] = [];

    const queue = new BulkUploadQueue({
      uploadFn: async (f) => {
        active += 1;
        maxSeen = Math.max(maxSeen, active);
        await new Promise((r) => setTimeout(r, 15));
        active -= 1;
        return { id: f.name };
      },
      onFileComplete: (res) => {
        completed.push(res.id);
      },
      sleepFn: async () => {},
      staggerMs: 0,
      maxConcurrency: 2,
    });

    const files = Array.from({ length: 6 }, (_, i) => fakeFile(`bill_${i}.png`));
    await queue.start(files);

    assert.equal(maxSeen, 2);
    assert.equal(completed.length, 6);
    assert.equal(queue.getState().status, 'finished');
  });

  it('cancel mid-batch lets active files finish and drops queued files', async () => {
    let releaseFirst!: () => void;
    const firstGate = new Promise<void>((r) => {
      releaseFirst = r;
    });

    const started: string[] = [];
    const queue = new BulkUploadQueue({
      uploadFn: async (f) => {
        started.push(f.name);
        if (started.length <= 2) {
          await firstGate;
        }
        return { id: f.name };
      },
      sleepFn: async () => {},
      staggerMs: 0,
      maxConcurrency: 2,
    });

    const files = Array.from({ length: 5 }, (_, i) => fakeFile(`doc_${i}.pdf`));
    const runPromise = queue.start(files);

    // Wait a tick for 2 active uploads to start
    await new Promise((r) => setTimeout(r, 10));
    queue.cancel();
    releaseFirst();
    await runPromise;

    const st = queue.getState();
    assert.equal(st.status, 'cancelled');
    assert.equal(st.done, 2);
    assert.equal(st.waitingCount, 0);
    assert.equal(st.total, 2);
  });

  it('retryFailed re-runs only failed files', async () => {
    const attemptsByFile = new Map<string, number>();

    const queue = new BulkUploadQueue({
      uploadFn: async (f) => {
        const prev = attemptsByFile.get(f.name) ?? 0;
        attemptsByFile.set(f.name, prev + 1);
        if (f.name === 'bad.pdf' && prev === 0) {
          throw new Error('Corrupt PDF');
        }
        return { id: f.name };
      },
      sleepFn: async () => {},
      staggerMs: 0,
    });

    await queue.start([fakeFile('good1.pdf'), fakeFile('bad.pdf'), fakeFile('good2.pdf')]);
    let st = queue.getState();
    assert.equal(st.done, 2);
    assert.equal(st.failed, 1);

    await queue.retryFailed();
    st = queue.getState();
    assert.equal(st.done, 3);
    assert.equal(st.failed, 0);
    assert.equal(attemptsByFile.get('good1.pdf'), 1);
    assert.equal(attemptsByFile.get('good2.pdf'), 1);
    assert.equal(attemptsByFile.get('bad.pdf'), 2);
  });

  it('on HTTP 429 pauses for Retry-After, retries once, and drops concurrency to 1; second 429 fails', async () => {
    const sleepCalls: number[] = [];
    const seenStates: BulkUploadState[] = [];
    let tailActive = 0;
    let maxTailConcurrent = 0;
    const attempts = new Map<string, number>();

    const queue = new BulkUploadQueue({
      uploadFn: async (f) => {
        if (f.name.startsWith('tail')) {
          tailActive += 1;
          maxTailConcurrent = Math.max(maxTailConcurrent, tailActive);
        }
        try {
          const count = (attempts.get(f.name) ?? 0) + 1;
          attempts.set(f.name, count);

          if (f.name === 'once429.pdf' && count === 1) {
            throw new RateLimitHttpError(12);
          }
          if (f.name === 'twice429.pdf') {
            throw new RateLimitHttpError(10);
          }
          await new Promise((r) => setTimeout(r, 10));
          return { id: f.name };
        } finally {
          if (f.name.startsWith('tail')) {
            tailActive -= 1;
          }
        }
      },
      onStateChange: (s) => seenStates.push(s),
      sleepFn: async (ms) => {
        sleepCalls.push(ms);
      },
      staggerMs: 0,
      maxConcurrency: 2,
    });

    await queue.start([
      fakeFile('once429.pdf'),
      fakeFile('twice429.pdf'),
      fakeFile('tail1.pdf'),
      fakeFile('tail2.pdf'),
    ]);

    const st = queue.getState();
    assert.equal(st.status, 'finished');
    assert.equal(st.done, 3);
    assert.equal(st.failed, 1);
    assert.equal(maxTailConcurrent, 1, 'Queue must drop to concurrency 1 after 429');
    assert.ok(sleepCalls.includes(12000), 'Should pause for Retry-After 12s');
    assert.ok(sleepCalls.includes(10000), 'Should pause for Retry-After 10s');
    assert.ok(
      seenStates.some((s) => s.activeFiles.some((af) => af.status === 'waiting-to-retry')),
      'Should expose waiting-to-retry state'
    );
  });

  it('tracks duplicate_of_hash responses separately from new imports and failed items', async () => {
    const completed: string[] = [];
    const queue = new BulkUploadQueue({
      uploadFn: async (f) => {
        if (f.name === 'dup.pdf') {
          return {
            id: 'inv_1_abcd',
            document_id: 'DOC-0001',
            vendor_name: 'Clicktech',
            rejected: true,
            duplicate_of_hash: true,
          };
        }
        if (f.name === 'bad.pdf') {
          throw new Error('Unsupported');
        }
        return { id: f.name, document_id: 'DOC-0002' };
      },
      onFileComplete: (_res, item) => {
        completed.push(`${item.fileName}:${item.status}`);
      },
      staggerMs: 0,
      maxConcurrency: 2,
    });

    await queue.start([fakeFile('new.pdf'), fakeFile('dup.pdf'), fakeFile('bad.pdf')]);

    const st = queue.getState();
    assert.equal(st.status, 'finished');
    assert.equal(st.done, 1);
    assert.equal(st.duplicates, 1);
    assert.equal(st.failed, 1);
    assert.deepEqual(st.duplicateItems, [
      {
        fileName: 'dup.pdf',
        existingId: 'inv_1_abcd',
        documentId: 'DOC-0001',
        vendorName: 'Clicktech',
        rejected: true,
      },
    ]);
    assert.ok(completed.includes('dup.pdf:duplicate'));
    assert.ok(completed.includes('new.pdf:done'));
  });
});
