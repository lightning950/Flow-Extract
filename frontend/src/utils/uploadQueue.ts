export type QueueFileStatus =
  | 'queued'
  | 'active'
  | 'waiting-to-retry'
  | 'done'
  | 'duplicate'
  | 'failed';

export type BatchStatus = 'idle' | 'running' | 'finished' | 'cancelled';

export interface QueueItem {
  id: string;
  file: File;
  fileName: string;
  status: QueueFileStatus;
  reason?: string;
  attempts: number;
  resultId?: string;
  duplicateMeta?: {
    documentId?: string;
    vendorName?: string;
    rejected?: boolean;
  };
}

export interface DuplicateItemSummary {
  fileName: string;
  existingId?: string;
  documentId?: string;
  vendorName?: string;
  rejected?: boolean;
}

export interface BulkUploadState {
  status: BatchStatus;
  total: number;
  done: number;
  duplicates: number;
  duplicateItems: DuplicateItemSummary[];
  failed: number;
  activeFiles: QueueItem[];
  waitingCount: number;
  items: QueueItem[];
  droppedNotice: string | null;
}

export class RateLimitHttpError extends Error {
  retryAfterSeconds: number;
  constructor(retryAfterSeconds = 15, message = 'Rate limit reached') {
    super(message);
    this.name = 'RateLimitHttpError';
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

export interface BulkUploadOptions {
  uploadFn: (file: File) => Promise<{ id: string; [key: string]: any }>;
  onFileComplete?: (result: { id: string; [key: string]: any }, item: QueueItem) => void | Promise<void>;
  onStateChange?: (state: BulkUploadState) => void;
  sleepFn?: (ms: number) => Promise<void>;
  maxFiles?: number;
  maxConcurrency?: number;
  staggerMs?: number;
  defaultRetryAfterSeconds?: number;
  allowedExtensions?: string[];
}

const DEFAULT_ALLOWED_EXTENSIONS = ['.pdf', '.png', '.jpg', '.jpeg', '.webp', '.eml'];

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export function getFileExtension(name: string): string {
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx).toLowerCase() : '';
}

export class BulkUploadQueue {
  private uploadFn: BulkUploadOptions['uploadFn'];
  private onFileComplete?: BulkUploadOptions['onFileComplete'];
  private onStateChange?: BulkUploadOptions['onStateChange'];
  private sleepFn: (ms: number) => Promise<void>;
  private maxFiles: number;
  private initialConcurrency: number;
  private currentConcurrency: number;
  private staggerMs: number;
  private defaultRetryAfterSeconds: number;
  private allowedExtensions: Set<string>;

  private items: QueueItem[] = [];
  private status: BatchStatus = 'idle';
  private droppedNotice: string | null = null;
  private cancelRequested = false;
  private inFlightCount = 0;
  private lastLaunchAt = 0;
  private batchRunId = 0;
  private activePromise: Promise<void> | null = null;
  private resolveActive: (() => void) | null = null;

  constructor(options: BulkUploadOptions) {
    this.uploadFn = options.uploadFn;
    this.onFileComplete = options.onFileComplete;
    this.onStateChange = options.onStateChange;
    this.sleepFn = options.sleepFn ?? defaultSleep;
    this.maxFiles = options.maxFiles ?? 50;
    this.initialConcurrency = options.maxConcurrency ?? 2;
    this.currentConcurrency = this.initialConcurrency;
    this.staggerMs = options.staggerMs ?? 500;
    this.defaultRetryAfterSeconds = options.defaultRetryAfterSeconds ?? 15;
    this.allowedExtensions = new Set(options.allowedExtensions ?? DEFAULT_ALLOWED_EXTENSIONS);
  }

  getState(): BulkUploadState {
    const clonedItems = this.items.map((it) => ({ ...it }));
    const activeFiles = clonedItems.filter(
      (it) => it.status === 'active' || it.status === 'waiting-to-retry'
    );
    const waitingCount = clonedItems.filter((it) => it.status === 'queued').length;
    const done = clonedItems.filter((it) => it.status === 'done').length;
    const dupItems = clonedItems.filter((it) => it.status === 'duplicate');
    const failed = clonedItems.filter((it) => it.status === 'failed').length;

    return {
      status: this.status,
      total: clonedItems.length,
      done,
      duplicates: dupItems.length,
      duplicateItems: dupItems.map((it) => ({
        fileName: it.fileName,
        existingId: it.resultId,
        documentId: it.duplicateMeta?.documentId,
        vendorName: it.duplicateMeta?.vendorName,
        rejected: it.duplicateMeta?.rejected,
      })),
      failed,
      activeFiles,
      waitingCount,
      items: clonedItems,
      droppedNotice: this.droppedNotice,
    };
  }

  private emit(): void {
    this.onStateChange?.(this.getState());
  }

  async start(rawFiles: File[]): Promise<void> {
    if (this.status === 'running') return;

    const validFiles = rawFiles.filter((f) =>
      this.allowedExtensions.has(getFileExtension(f.name))
    );
    const unsupportedCount = rawFiles.length - validFiles.length;

    let accepted = validFiles;
    let notice: string | null = null;

    if (validFiles.length > this.maxFiles) {
      accepted = validFiles.slice(0, this.maxFiles);
      const dropped = validFiles.length - this.maxFiles;
      notice = `Only the first ${this.maxFiles} files were queued (${dropped} skipped).`;
    } else if (unsupportedCount > 0 && validFiles.length > 0) {
      notice = `${unsupportedCount} unsupported ${unsupportedCount === 1 ? 'file' : 'files'} skipped.`;
    } else if (unsupportedCount > 0 && validFiles.length === 0) {
      notice = 'No supported invoice files selected.';
    }

    this.droppedNotice = notice;
    if (accepted.length === 0) {
      this.items = [];
      this.status = 'idle';
      this.emit();
      return;
    }

    this.items = accepted.map((file, idx) => ({
      id: `upload-${Date.now()}-${idx}-${Math.random().toString(36).slice(2, 7)}`,
      file,
      fileName: file.name,
      status: 'queued',
      attempts: 0,
    }));

    await this.runQueue();
  }

  async retryFailed(): Promise<void> {
    if (this.status === 'running') return;
    const failedItems = this.items.filter((it) => it.status === 'failed');
    if (failedItems.length === 0) return;

    for (const item of failedItems) {
      item.status = 'queued';
      item.reason = undefined;
      item.attempts = 0;
    }
    this.droppedNotice = null;
    await this.runQueue();
  }

  cancel(): void {
    if (this.status !== 'running') return;
    this.cancelRequested = true;
    // Drop queued items immediately; in-flight items finish cleanly
    this.items = this.items.filter((it) => it.status !== 'queued');
    this.emit();
  }

  reset(): void {
    if (this.status === 'running') return;
    this.items = [];
    this.status = 'idle';
    this.droppedNotice = null;
    this.emit();
  }

  private async runQueue(): Promise<void> {
    this.batchRunId += 1;
    const runId = this.batchRunId;
    this.cancelRequested = false;
    this.currentConcurrency = this.initialConcurrency;
    this.status = 'running';
    this.lastLaunchAt = 0;
    this.emit();

    this.activePromise = new Promise<void>((resolve) => {
      this.resolveActive = resolve;
    });

    this.pump(runId);
    await this.activePromise;
  }

  private pump(runId: number): void {
    if (runId !== this.batchRunId) return;

    if (!this.cancelRequested) {
      while (this.inFlightCount < this.currentConcurrency) {
        const nextItem = this.items.find((it) => it.status === 'queued');
        if (!nextItem) break;

        nextItem.status = 'active';
        this.inFlightCount += 1;
        this.emit();

        void this.launchItem(nextItem, runId);
      }
    }

    if (this.inFlightCount === 0 && !this.items.some((it) => it.status === 'queued')) {
      this.status = this.cancelRequested ? 'cancelled' : 'finished';
      this.emit();
      this.resolveActive?.();
      this.resolveActive = null;
      this.activePromise = null;
    }
  }

  private async launchItem(item: QueueItem, runId: number): Promise<void> {
    try {
      // Enforce stagger between upload launches
      if (this.staggerMs > 0) {
        const now = Date.now();
        const elapsed = now - this.lastLaunchAt;
        if (this.lastLaunchAt > 0 && elapsed < this.staggerMs) {
          const waitMs = this.staggerMs - elapsed;
          this.lastLaunchAt = now + waitMs;
          await this.sleepFn(waitMs);
        } else {
          this.lastLaunchAt = now;
        }
      }

      if (this.cancelRequested && item.attempts === 0 && item.status !== 'active') {
        return;
      }

      await this.executeWithSingleRateLimitRetry(item);
    } finally {
      this.inFlightCount -= 1;
      this.emit();
      this.pump(runId);
    }
  }

  private async executeWithSingleRateLimitRetry(item: QueueItem): Promise<void> {
    while (true) {
      item.attempts += 1;
      try {
        const result = await this.uploadFn(item.file);
        if (result?.duplicate_of_hash) {
          item.status = 'duplicate';
          item.resultId = result?.id;
          item.duplicateMeta = {
            documentId: result?.document_id,
            vendorName: result?.vendor_name,
            rejected: Boolean(result?.rejected),
          };
        } else {
          item.status = 'done';
          item.resultId = result?.id;
        }
        this.emit();
        if (this.onFileComplete) {
          await this.onFileComplete(result, item);
        }
        return;
      } catch (err: any) {
        const rateLimitInfo = extractRateLimitInfo(err, this.defaultRetryAfterSeconds);
        if (rateLimitInfo.isRateLimit) {
          // Drop whole queue to concurrency 1 for the rest of the batch
          this.currentConcurrency = 1;
          if (item.attempts === 1) {
            item.status = 'waiting-to-retry';
            this.emit();
            await this.sleepFn(rateLimitInfo.retryAfterSeconds * 1000);
            item.status = 'active';
            this.emit();
            continue;
          }
          item.status = 'failed';
          item.reason = 'Rate limit reached after retry';
          this.emit();
          return;
        }

        item.status = 'failed';
        item.reason = extractErrorMessage(err);
        this.emit();
        return;
      }
    }
  }
}

function extractRateLimitInfo(
  err: any,
  defaultSeconds: number
): { isRateLimit: boolean; retryAfterSeconds: number } {
  if (err instanceof RateLimitHttpError) {
    return { isRateLimit: true, retryAfterSeconds: err.retryAfterSeconds || defaultSeconds };
  }
  const status = err?.response?.status ?? err?.status;
  if (status === 429) {
    const headerVal = err?.response?.headers?.['retry-after'] ?? err?.response?.headers?.['Retry-After'];
    const bodyVal = err?.response?.data?.retry_after;
    const parsed = Number(headerVal ?? bodyVal);
    return {
      isRateLimit: true,
      retryAfterSeconds: Number.isFinite(parsed) && parsed > 0 ? parsed : defaultSeconds,
    };
  }
  return { isRateLimit: false, retryAfterSeconds: defaultSeconds };
}

function extractErrorMessage(err: any): string {
  const detail = err?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail.trim();
  if (typeof err?.response?.data === 'string' && err.response.data.trim()) {
    return err.response.data.trim();
  }
  if (typeof err?.message === 'string' && err.message.trim()) return err.message.trim();
  return 'Could not read this file';
}
