export const COLD_START_DELAYS_MS = [2000, 3000, 5000, 8000, 12000, 15000, 20000, 25000]; // ~90s total

export function isColdStartError(err: any, isOnline = true): boolean {
  if (!isOnline) return false;
  const status = err?.response?.status ?? err?.status;
  if (status === 502 || status === 503 || status === 504) {
    return true;
  }
  if (!err?.response) {
    const code = String(err?.code || '');
    const msg = String(err?.message || '').toLowerCase();
    return (
      code === 'ECONNABORTED' ||
      code === 'ERR_NETWORK' ||
      msg.includes('network') ||
      msg.includes('timeout') ||
      msg.includes('failed to fetch')
    );
  }
  return false;
}

export interface ColdStartOptions {
  delaysMs?: number[];
  isOnline?: () => boolean;
  sleepFn?: (ms: number) => Promise<void>;
  shouldAbort?: () => boolean;
  onWakingUp?: (attempt: number, maxAttempts: number, nextDelayMs: number) => void;
}

const defaultSleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

export async function runWithColdStartRetry<T>(
  fn: () => Promise<T>,
  opts: ColdStartOptions = {}
): Promise<T> {
  const delays = opts.delaysMs ?? COLD_START_DELAYS_MS;
  const isOnline = opts.isOnline ?? (() => (typeof navigator !== 'undefined' ? navigator.onLine : true));
  const sleepFn = opts.sleepFn ?? defaultSleep;

  let attempt = 0;
  while (true) {
    if (opts.shouldAbort?.()) {
      throw new Error('Aborted');
    }
    try {
      return await fn();
    } catch (err) {
      if (opts.shouldAbort?.()) throw err;
      const online = isOnline();
      if (!isColdStartError(err, online) || attempt >= delays.length) {
        throw err;
      }
      const delayMs = delays[attempt];
      attempt += 1;
      opts.onWakingUp?.(attempt, delays.length, delayMs);
      await sleepFn(delayMs);
    }
  }
}
