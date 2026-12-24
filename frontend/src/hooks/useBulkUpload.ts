import { useCallback, useEffect, useRef, useState } from 'react';
import { uploadInvoiceFile } from '../api/client';
import {
  BulkUploadQueue,
  type BulkUploadState,
  type QueueItem,
} from '../utils/uploadQueue';

export function useBulkUpload(
  onFileComplete?: (result: { id: string; [key: string]: any }, item: QueueItem) => void | Promise<void>
) {
  const onFileCompleteRef = useRef(onFileComplete);
  onFileCompleteRef.current = onFileComplete;

  const queueRef = useRef<BulkUploadQueue | null>(null);
  const [state, setState] = useState<BulkUploadState>({
    status: 'idle',
    total: 0,
    done: 0,
    duplicates: 0,
    duplicateItems: [],
    failed: 0,
    activeFiles: [],
    waitingCount: 0,
    items: [],
    droppedNotice: null,
  });

  if (!queueRef.current) {
    queueRef.current = new BulkUploadQueue({
      uploadFn: uploadInvoiceFile,
      onFileComplete: (res, item) => onFileCompleteRef.current?.(res, item),
      onStateChange: (next) => setState(next),
    });
  }

  useEffect(() => {
    return () => {
      queueRef.current?.cancel();
    };
  }, []);

  const start = useCallback((files: File[]) => {
    return queueRef.current!.start(files);
  }, []);

  const cancel = useCallback(() => {
    queueRef.current!.cancel();
  }, []);

  const retryFailed = useCallback(() => {
    return queueRef.current!.retryFailed();
  }, []);

  const reset = useCallback(() => {
    queueRef.current!.reset();
  }, []);

  return { state, start, cancel, retryFailed, reset };
}
