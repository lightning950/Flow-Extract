import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import type { KPIs, InvoiceSummaryItem, InvoiceDetailResponse } from './types';
import {
  fetchMetrics,
  fetchInvoices,
  fetchInvoiceDetail,
  fetchJobs,
  retryJob,
  deleteWorkspace,
  saveInvoiceCorrection,
  rejectInvoice,
  restoreInvoice,
  deleteInvoice,
  type WorkspaceJobItem,
} from './api/client';
import { useBulkUpload } from './hooks/useBulkUpload';
import { TopNav } from './components/TopNav';
import { Queue } from './components/Queue';
import { Viewer } from './components/Viewer';
import { AuditDrawer } from './components/AuditDrawer';
import { Arc } from './components/Arc';
import { getInitials, getHue, formatDisplayDate } from './utils/format';
import { toggleAskTab, type RightPanelTab } from './utils/askPanel';
import { clearAllChatStorage } from './utils/askPanel';
import { runWithColdStartRetry } from './utils/coldStart';
import {
  LEFT_DEFAULT_PX,
  LEFT_MAX_PX,
  LEFT_MIN_PX,
  RAIL_WIDTH_PX,
  RIGHT_DEFAULT_PX,
  RIGHT_MAX_PX,
  RIGHT_MIN_PX,
  clampPanelWidth,
  computeKeyboardResizeWidth,
  loadSavedPanelLayout,
  savePanelPreference,
  type PanelLayoutState,
} from './utils/panelLayout';

export function App() {
  const [theme, setTheme] = useState<'light' | 'dark'>('dark');
  const [filter, setFilter] = useState<string>('NEEDS_REVIEW');
  const [kpis, setKpis] = useState<KPIs | null>(null);
  const [invoices, setInvoices] = useState<InvoiceSummaryItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [currentInvoice, setCurrentInvoice] = useState<InvoiceDetailResponse | null>(null);
  const [isLoadingQueue, setIsLoadingQueue] = useState(true);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);
  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const [recentlyFinishedIds, setRecentlyFinishedIds] = useState<Set<string>>(new Set());
  const [isWindowDragOver, setIsWindowDragOver] = useState(false);
  const dragDepthRef = useRef(0);
  const firstVisitFileInputRef = useRef<HTMLInputElement>(null);
  const [showDuplicateConfirm, setShowDuplicateConfirm] = useState(false);
  const [showRejectDialog, setShowRejectDialog] = useState(false);
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [rightTab, setRightTab] = useState<RightPanelTab>('review');
  const [rejectionReason, setRejectionReason] = useState('');
  const [filteredIds, setFilteredIds] = useState<Set<string> | null>(null);
  const [visibleIds, setVisibleIds] = useState<string[] | null>(null);
  const [targetDocToShow, setTargetDocToShow] = useState<InvoiceDetailResponse | null>(null);
  const [panelLayout, setPanelLayout] = useState<PanelLayoutState>(() =>
    loadSavedPanelLayout(typeof window !== 'undefined' ? window.innerWidth : 1440)
  );
  const [draggingSide, setDraggingSide] = useState<'left' | 'right' | null>(null);
  const [askUnread, setAskUnread] = useState(false);
  const [jobs, setJobs] = useState<WorkspaceJobItem[]>([]);
  const appMainRef = useRef<HTMLDivElement>(null);
  const detailBodyRef = useRef<HTMLDivElement>(null);
  const dragRafRef = useRef<number | null>(null);
  const pendingDragWidthRef = useRef<number | null>(null);

  // Sync theme with data-theme attribute on root
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  const toggleTheme = () => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  };

  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = (msg: string) => {
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current);
    }
    setToastMessage(msg);
    toastTimerRef.current = setTimeout(() => {
      setToastMessage(null);
      toastTimerRef.current = null;
    }, 3800);
  };

  const prevDoneJobIdsRef = useRef<Set<string>>(new Set());
  const [startupStatus, setStartupStatus] = useState<'loading' | 'waking' | 'ready' | 'offline' | 'error'>('loading');

  const loadData = useCallback(async () => {
    try {
      const [metricsData, invoicesData, jobsData] = await runWithColdStartRetry(
        () =>
          Promise.all([
            fetchMetrics(),
            fetchInvoices(),
            fetchJobs().catch(() => []),
          ]),
        {
          onWakingUp: () => {
            setStartupStatus('waking');
          },
        }
      );
      setStartupStatus('ready');
      setKpis(metricsData);
      setInvoices(invoicesData);
      setJobs(jobsData);
      prevDoneJobIdsRef.current = new Set(
        jobsData.filter((j) => j.status === 'done').map((j) => j.id)
      );

      if (invoicesData.length > 0 && !selectedId) {
        const priorityDoc =
          invoicesData.find((i) => i.needs_review) || invoicesData[0];
        setSelectedId(priorityDoc.id);
      }
    } catch (err) {
      console.error('Failed to load initial data:', err);
      if (typeof navigator !== 'undefined' && navigator.onLine === false) {
        setStartupStatus('offline');
      } else {
        setStartupStatus((prev) => (prev === 'ready' ? 'ready' : 'error'));
      }
    } finally {
      setIsLoadingQueue(false);
    }
  }, [selectedId]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const list = await fetchJobs();
        if (!active) return;
        setJobs(list);
        const newlyDone = list.some(
          (j) => j.status === 'done' && !prevDoneJobIdsRef.current.has(j.id)
        );
        if (newlyDone) {
          void loadData();
        }
      } catch {
        // ignore polling error
      }
    };
    const hasPending = jobs.some((j) => j.status === 'queued' || j.status === 'running');
    if (!hasPending) return;
    const t = setInterval(poll, 1500);
    return () => {
      active = false;
      clearInterval(t);
    };
  }, [jobs, loadData]);

  const handleRetryJob = useCallback(async (jobId: string) => {
    try {
      await retryJob(jobId);
      const list = await fetchJobs();
      setJobs(list);
      showToast('Job re-queued');
    } catch {
      showToast('Failed to retry job');
    }
  }, []);

  const handleDeleteWorkspace = useCallback(async () => {
    if (!window.confirm('Delete all invoices, audit logs, and chat history in this workspace?')) return;
    try {
      await deleteWorkspace();
      setInvoices([]);
      setSelectedId(null);
      setCurrentInvoice(null);
      setJobs([]);
      clearAllChatStorage();
      showToast('Workspace data deleted');
    } catch {
      showToast('Failed to delete workspace');
    }
  }, []);

  // Load detail whenever selectedId changes
  useEffect(() => {
    if (!selectedId) return;
    let isCancelled = false;
    setIsLoadingDetail(true);

    fetchInvoiceDetail(selectedId)
      .then((detail) => {
        if (!isCancelled) {
          setCurrentInvoice(detail);
        }
      })
      .catch((err) => {
        console.error(`Failed to load invoice ${selectedId}:`, err);
      })
      .finally(() => {
        if (!isCancelled) {
          setIsLoadingDetail(false);
        }
      });

    return () => {
      isCancelled = true;
    };
  }, [selectedId]);

  // Keyboard navigation & Pager: strictly follows the active, filtered and sorted queue
  const effectiveIds = useMemo(() => {
    return visibleIds !== null ? visibleIds : invoices.map((i) => i.id);
  }, [visibleIds, invoices]);

  const currentIndex = useMemo(() => {
    if (!selectedId) return -1;
    return effectiveIds.indexOf(selectedId);
  }, [effectiveIds, selectedId]);

  const askWorkspaceMeta = useMemo(() => {
    const rejectedCount = invoices.filter((i) => i.rejected).length;
    const duplicateCount = invoices.filter((i) => !i.rejected && i.is_duplicate).length;
    const valid = invoices.filter((i) => !i.rejected && !i.is_duplicate);
    const categories = Array.from(new Set(valid.map((i) => i.gl_category || 'Other')));
    const vendors = Array.from(new Set(valid.map((i) => i.vendor_name).filter(Boolean)));
    return {
      totalInvoices: invoices.length,
      validCount: valid.length,
      rejectedCount,
      duplicateCount,
      categories,
      vendors,
    };
  }, [invoices]);

  const handleNextDoc = useCallback(() => {
    if (currentIndex >= 0 && currentIndex < effectiveIds.length - 1) {
      setSelectedId(effectiveIds[currentIndex + 1]);
    }
  }, [currentIndex, effectiveIds]);

  const handlePrevDoc = useCallback(() => {
    if (currentIndex > 0) {
      setSelectedId(effectiveIds[currentIndex - 1]);
    }
  }, [currentIndex, effectiveIds]);

  const executeApproval = async () => {
    if (!currentInvoice) return;
    try {
      await saveInvoiceCorrection(currentInvoice.id, currentInvoice.invoice, true);
      setCurrentInvoice({
        ...currentInvoice,
        needs_review: false,
        human_reviewed: true,
        humanized_issues: [],
      });
      setShowDuplicateConfirm(false);
      showToast('Invoice approved');
      loadData();
    } catch (e) {
      console.error('Failed to approve invoice:', e);
    }
  };

  const handleApprove = async () => {
    if (!currentInvoice || currentInvoice.rejected) return;
    const hasDuplicateIssue = currentInvoice.humanized_issues?.some(
      (iss) => iss.check === 'duplicate_invoice'
    );
    if (hasDuplicateIssue) {
      setShowDuplicateConfirm(true);
      return;
    }
    await executeApproval();
  };

  const executeRejection = async () => {
    if (!currentInvoice) return;
    try {
      const updated = await rejectInvoice(currentInvoice.id, rejectionReason);
      setCurrentInvoice(updated);
      setShowRejectDialog(false);
      setRejectionReason('');
      showToast('Invoice marked as rejected');
      await loadData();
    } catch (e) {
      console.error('Failed to reject invoice:', e);
      showToast('Failed to reject invoice');
    }
  };

  const handleRestore = async () => {
    if (!currentInvoice) return;
    try {
      const updated = await restoreInvoice(currentInvoice.id);
      setCurrentInvoice(updated);
      showToast('Invoice restored to review queue');
      await loadData();
    } catch (e) {
      console.error('Failed to restore invoice:', e);
      showToast('Failed to restore invoice');
    }
  };

  const executeDelete = async () => {
    if (!currentInvoice || isDeleting) return;
    const deletedId = currentInvoice.id;
    const nextId =
      currentIndex >= 0 && currentIndex < effectiveIds.length - 1
        ? effectiveIds[currentIndex + 1]
        : currentIndex > 0
        ? effectiveIds[currentIndex - 1]
        : null;

    setIsDeleting(true);
    try {
      await deleteInvoice(deletedId);
      setShowDeleteDialog(false);
      setSelectedId(nextId);
      if (!nextId) {
        setCurrentInvoice(null);
      }
      showToast('Invoice deleted');
      await loadData();
    } catch (e) {
      console.error('Failed to delete invoice:', e);
      showToast('Failed to delete invoice');
    } finally {
      setIsDeleting(false);
    }
  };

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'j') {
        e.preventDefault();
        setRightTab((prev) => toggleAskTab(prev));
        return;
      }

      // Don't capture when typing in inputs/textareas/selects
      const tag = (e.target as HTMLElement)?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;

      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setPanelLayout((prev) => {
          const next = !prev.leftCollapsed;
          savePanelPreference('leftCollapsed', next);
          return { ...prev, leftCollapsed: next };
        });
        return;
      }

      if ((e.ctrlKey || e.metaKey) && e.altKey && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setPanelLayout((prev) => {
          const next = !prev.rightCollapsed;
          savePanelPreference('rightCollapsed', next);
          return { ...prev, rightCollapsed: next };
        });
        return;
      }

      if (e.key === 'j' || e.key === 'J') {
        e.preventDefault();
        handleNextDoc();
      } else if (e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        handlePrevDoc();
      } else if (e.key === 'a' || e.key === 'A') {
        e.preventDefault();
        if (currentInvoice && !currentInvoice.rejected && currentInvoice.needs_review) {
          handleApprove();
        }
      } else if (e.key === '/') {
        e.preventDefault();
        document.getElementById('search-input')?.focus();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleNextDoc, handlePrevDoc, currentInvoice]);

  useEffect(() => {
    const onResize = () => {
      const vw = window.innerWidth;
      setPanelLayout((prev) => {
        const rightEff = prev.rightCollapsed ? RAIL_WIDTH_PX : prev.rightWidth;
        const leftWidth = clampPanelWidth('left', prev.leftWidth, rightEff, vw);
        const leftEff = prev.leftCollapsed ? RAIL_WIDTH_PX : leftWidth;
        const rightWidth = clampPanelWidth('right', prev.rightWidth, leftEff, vw);
        if (leftWidth === prev.leftWidth && rightWidth === prev.rightWidth) return prev;
        return { ...prev, leftWidth, rightWidth };
      });
    };
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      if (dragRafRef.current !== null) cancelAnimationFrame(dragRafRef.current);
    };
  }, []);

  useEffect(() => {
    if (!panelLayout.rightCollapsed && rightTab === 'ask' && askUnread) {
      setAskUnread(false);
    }
  }, [panelLayout.rightCollapsed, rightTab, askUnread]);

  const toggleLeftCollapsed = useCallback(() => {
    setPanelLayout((prev) => {
      const next = !prev.leftCollapsed;
      savePanelPreference('leftCollapsed', next);
      return { ...prev, leftCollapsed: next };
    });
  }, []);

  const toggleRightCollapsed = useCallback(() => {
    setPanelLayout((prev) => {
      const next = !prev.rightCollapsed;
      savePanelPreference('rightCollapsed', next);
      return { ...prev, rightCollapsed: next };
    });
  }, []);

  const expandRightToTab = useCallback((targetTab: RightPanelTab) => {
    setRightTab(targetTab);
    if (targetTab === 'ask') setAskUnread(false);
    setPanelLayout((prev) => {
      if (prev.rightCollapsed) {
        savePanelPreference('rightCollapsed', false);
        return { ...prev, rightCollapsed: false };
      }
      return prev;
    });
  }, []);

  const startPanelDrag = (side: 'left' | 'right', e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    setDraggingSide(side);
  };

  const movePanelDrag = (side: 'left' | 'right', e: React.PointerEvent<HTMLDivElement>) => {
    if (draggingSide !== side) return;
    const vw = window.innerWidth;
    const otherEff =
      side === 'left'
        ? panelLayout.rightCollapsed
          ? RAIL_WIDTH_PX
          : panelLayout.rightWidth
        : panelLayout.leftCollapsed
        ? RAIL_WIDTH_PX
        : panelLayout.leftWidth;
    const raw = side === 'left' ? e.clientX : vw - e.clientX;
    const clamped = clampPanelWidth(side, raw, otherEff, vw);
    pendingDragWidthRef.current = clamped;

    if (dragRafRef.current === null) {
      dragRafRef.current = requestAnimationFrame(() => {
        dragRafRef.current = null;
        const w = pendingDragWidthRef.current;
        if (w === null) return;
        if (side === 'left' && appMainRef.current) {
          appMainRef.current.style.setProperty('--left-panel-w', `${w}px`);
        } else if (side === 'right' && detailBodyRef.current) {
          detailBodyRef.current.style.setProperty('--right-panel-w', `${w}px`);
        }
      });
    }
  };

  const endPanelDrag = (side: 'left' | 'right', e: React.PointerEvent<HTMLDivElement>) => {
    if (draggingSide !== side) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    setDraggingSide(null);
    const finalW = pendingDragWidthRef.current;
    pendingDragWidthRef.current = null;
    if (finalW !== null) {
      setPanelLayout((prev) => {
        if (side === 'left') {
          savePanelPreference('leftWidth', finalW);
          return { ...prev, leftWidth: finalW };
        }
        savePanelPreference('rightWidth', finalW);
        return { ...prev, rightWidth: finalW };
      });
    }
  };

  const resetPanelWidth = (side: 'left' | 'right') => {
    const vw = window.innerWidth;
    setPanelLayout((prev) => {
      if (side === 'left') {
        const rightEff = prev.rightCollapsed ? RAIL_WIDTH_PX : prev.rightWidth;
        const w = clampPanelWidth('left', LEFT_DEFAULT_PX, rightEff, vw);
        savePanelPreference('leftWidth', w);
        return { ...prev, leftWidth: w };
      }
      const leftEff = prev.leftCollapsed ? RAIL_WIDTH_PX : prev.leftWidth;
      const w = clampPanelWidth('right', RIGHT_DEFAULT_PX, leftEff, vw);
      savePanelPreference('rightWidth', w);
      return { ...prev, rightWidth: w };
    });
  };

  const handleSeparatorKeyDown = (side: 'left' | 'right', e: React.KeyboardEvent<HTMLDivElement>) => {
    const vw = window.innerWidth;
    const otherEff =
      side === 'left'
        ? panelLayout.rightCollapsed
          ? RAIL_WIDTH_PX
          : panelLayout.rightWidth
        : panelLayout.leftCollapsed
        ? RAIL_WIDTH_PX
        : panelLayout.leftWidth;
    const cur = side === 'left' ? panelLayout.leftWidth : panelLayout.rightWidth;
    const next = computeKeyboardResizeWidth(side, e.key, e.shiftKey, cur, otherEff, vw);
    if (next === null) return;
    e.preventDefault();
    setPanelLayout((prev) => {
      if (side === 'left') {
        savePanelPreference('leftWidth', next);
        return { ...prev, leftWidth: next };
      }
      savePanelPreference('rightWidth', next);
      return { ...prev, rightWidth: next };
    });
  };

  const handleSelectDocId = useCallback(
    (docId: string) => {
      const match = invoices.find((inv) => inv.document_id === docId || inv.id === docId);
      if (match) {
        setSelectedId(match.id);
      } else {
        showToast(`Document ${docId} is not in the current list`);
      }
    },
    [invoices]
  );

  const handleInvoiceUpdated = (updated: InvoiceDetailResponse) => {
    setCurrentInvoice(updated);
    showToast('Corrections saved');
    loadData();
  };

  const handleUploadComplete = useCallback(
    async (result: { id: string; [key: string]: any }, item?: { fileName: string }) => {
      if (result?.duplicate_of_hash) {
        if (result.id) {
          setSelectedId(result.id);
        }
        const docLabel = result.document_id || result.id || 'an existing invoice';
        const statusSuffix = result.rejected ? ' (Rejected)' : '';
        const namePrefix = item?.fileName ? `${item.fileName} was already` : 'Already';
        showToast(`${namePrefix} imported as ${docLabel}${statusSuffix}`);
        await loadData();
        return;
      }

      if (result?.id) {
        setRecentlyFinishedIds((prev) => {
          const next = new Set(prev);
          next.add(result.id);
          return next;
        });
        setTimeout(() => {
          setRecentlyFinishedIds((prev) => {
            if (!prev.has(result.id)) return prev;
            const next = new Set(prev);
            next.delete(result.id);
            return next;
          });
        }, 1500);
      }
      await loadData();
    },
    [loadData]
  );

  const {
    state: bulkState,
    start: startBulkUpload,
    cancel: cancelBulkUpload,
    retryFailed: retryFailedUploads,
    reset: resetBulkUpload,
  } = useBulkUpload(handleUploadComplete);

  useEffect(() => {
    if (bulkState.droppedNotice) {
      showToast(bulkState.droppedNotice);
    }
  }, [bulkState.droppedNotice]);

  useEffect(() => {
    if (bulkState.status === 'finished' && bulkState.duplicates > 1) {
      showToast(`${bulkState.duplicates} files were already imported and skipped`);
    }
  }, [bulkState.status, bulkState.duplicates]);

  // Window-wide drag and drop for files only (ignores text/image drags inside the page)
  useEffect(() => {
    const hasFiles = (e: DragEvent) =>
      Array.from(e.dataTransfer?.types ?? []).includes('Files');

    const onDragEnter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepthRef.current += 1;
      setIsWindowDragOver(true);
    };

    const onDragOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) {
        e.dataTransfer.dropEffect = 'copy';
      }
    };

    const onDragLeave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
      if (dragDepthRef.current === 0) {
        setIsWindowDragOver(false);
      }
    };

    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepthRef.current = 0;
      setIsWindowDragOver(false);
      const files = Array.from(e.dataTransfer?.files ?? []);
      if (files.length > 0) {
        void startBulkUpload(files);
      }
    };

    window.addEventListener('dragenter', onDragEnter);
    window.addEventListener('dragover', onDragOver);
    window.addEventListener('dragleave', onDragLeave);
    window.addEventListener('drop', onDrop);
    return () => {
      window.removeEventListener('dragenter', onDragEnter);
      window.removeEventListener('dragover', onDragOver);
      window.removeEventListener('dragleave', onDragLeave);
      window.removeEventListener('drop', onDrop);
    };
  }, [startBulkUpload]);

  const vendorName = currentInvoice?.invoice?.vendor_name || 'Document Detail';
  const invoiceNum = currentInvoice?.invoice?.invoice_number || 'UNKNOWN';

  const isSelectedDocHidden = Boolean(
    selectedId && filteredIds && !filteredIds.has(selectedId)
  );

  const handleShowInList = () => {
    if (!currentInvoice) return;

    if (filter === 'NEEDS_REVIEW' && (currentInvoice.rejected || !currentInvoice.needs_review)) {
      setFilter('ALL');
    } else if (filter === 'APPROVED' && (currentInvoice.rejected || currentInvoice.needs_review)) {
      setFilter('ALL');
    } else if (filter === 'REJECTED' && !currentInvoice.rejected) {
      setFilter('ALL');
    }

    setTargetDocToShow(currentInvoice);
  };

  return (
    <div className={`app-shell ${isWindowDragOver ? 'window-drag-active' : ''}`} id="app">
      {/* Unified Executive Top Navigation Bar */}
      <TopNav
        kpis={kpis}
        totalInvoices={invoices.length}
        visibleIds={visibleIds}
        theme={theme}
        onToggleTheme={toggleTheme}
        bulkState={bulkState}
        onUploadFiles={(files) => {
          void startBulkUpload(files);
        }}
        onCancelUpload={cancelBulkUpload}
        onRetryFailed={() => {
          void retryFailedUploads();
        }}
        onResetUpload={resetBulkUpload}
        onOpenChat={() => {
          if (panelLayout.rightCollapsed) {
            expandRightToTab('ask');
          } else {
            setRightTab((prev) => toggleAskTab(prev));
          }
        }}
        onDeleteWorkspace={() => {
          void handleDeleteWorkspace();
        }}
        showToast={showToast}
      />

      {/* Main 3-Column Workspace (Queue | Viewer | Right Panel) */}
      <div
        ref={appMainRef}
        className={`app-main${draggingSide ? ' is-dragging' : ''}${panelLayout.leftCollapsed ? ' left-collapsed' : ''}`}
        style={
          {
            '--left-panel-w': `${panelLayout.leftCollapsed ? RAIL_WIDTH_PX : panelLayout.leftWidth}px`,
          } as React.CSSProperties
        }
      >
        {/* Column 1: Document Queue or Collapsed Left Rail */}
        {panelLayout.leftCollapsed ? (
          <aside className="panel-rail left-rail" aria-label="Collapsed invoice list">
            <button
              type="button"
              className="rail-btn"
              onClick={toggleLeftCollapsed}
              aria-expanded={false}
              aria-controls="left-queue-panel"
              aria-label={`Expand invoice list (${invoices.length} invoices)`}
              title={`Expand invoice list (${invoices.length} invoices) — Ctrl/Cmd+B`}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M3 4h10M3 8h10M3 12h7" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
              <span className="rail-count">{invoices.length}</span>
            </button>
          </aside>
        ) : (
          <div className="left-pane-slot">
            <Queue
              invoices={invoices}
              selectedId={selectedId}
              onSelect={(id) => setSelectedId(id)}
              isLoading={isLoadingQueue}
              filter={filter}
              onFilterChange={(f) => setFilter(f)}
              bulkState={bulkState}
              recentlyFinishedIds={recentlyFinishedIds}
              onFilteredIdsChange={setFilteredIds}
              onVisibleIdsChange={setVisibleIds}
              targetDocToShow={targetDocToShow}
              onTargetDocHandled={() => setTargetDocToShow(null)}
              isCollapsed={panelLayout.leftCollapsed}
              onToggleCollapse={toggleLeftCollapsed}
              jobs={jobs}
              onRetryJob={(jid) => {
                void handleRetryJob(jid);
              }}
            />
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize invoice list panel"
              aria-valuenow={panelLayout.leftWidth}
              aria-valuemin={LEFT_MIN_PX}
              aria-valuemax={LEFT_MAX_PX}
              tabIndex={0}
              className={`panel-resizer left-resizer${draggingSide === 'left' ? ' active' : ''}`}
              onPointerDown={(e) => startPanelDrag('left', e)}
              onPointerMove={(e) => movePanelDrag('left', e)}
              onPointerUp={(e) => endPanelDrag('left', e)}
              onPointerCancel={(e) => endPanelDrag('left', e)}
              onDoubleClick={() => resetPanelWidth('left')}
              onKeyDown={(e) => handleSeparatorKeyDown('left', e)}
              title="Drag to resize, double-click to reset"
            />
          </div>
        )}

        {/* Column 2: Document & Extracted Data Detail (or First-Visit Empty State) */}
        <section className="detail" aria-label="Document">
          {invoices.length === 0 ? (
            <div
              ref={detailBodyRef}
              className={`detail-body${rightTab === 'ask' && !panelLayout.rightCollapsed ? '' : ' right-collapsed'}`}
              id="detail-body"
              data-view="data"
              style={
                {
                  '--right-panel-w': `${
                    rightTab === 'ask' && !panelLayout.rightCollapsed ? panelLayout.rightWidth : 0
                  }px`,
                } as React.CSSProperties
              }
            >
              {startupStatus === 'waking' ? (
                <div className="first-visit-wrap">
                  <div className="first-visit-card" role="status" aria-live="polite">
                    <div style={{ marginBottom: '12px' }}>
                      <Arc state="checking" size="welcome" />
                    </div>
                    <h1 className="first-visit-title">Waking up server</h1>
                    <p className="first-visit-body">
                      This free-tier instance sleeps when idle. Retrying automatically — this usually takes 30–50 seconds.
                    </p>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => void loadData()}
                    >
                      Retry now
                    </button>
                  </div>
                </div>
              ) : startupStatus === 'offline' ? (
                <div className="first-visit-wrap">
                  <div className="first-visit-card" role="status" aria-live="polite">
                    <div style={{ marginBottom: '12px' }}>
                      <Arc state="offline" size="welcome" />
                    </div>
                    <h1 className="first-visit-title">You appear to be offline</h1>
                    <p className="first-visit-body">
                      Check your internet connection and retry.
                    </p>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => {
                        setStartupStatus('loading');
                        void loadData();
                      }}
                    >
                      Retry
                    </button>
                  </div>
                </div>
              ) : startupStatus === 'error' ? (
                <div className="first-visit-wrap">
                  <div className="first-visit-card" role="status" aria-live="polite">
                    <div style={{ marginBottom: '12px' }}>
                      <Arc state="ready" size="welcome" />
                    </div>
                    <h1 className="first-visit-title">Could not reach server</h1>
                    <p className="first-visit-body">
                      The server did not respond in time. Try again in a moment.
                    </p>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => {
                        setStartupStatus('loading');
                        void loadData();
                      }}
                    >
                      Retry
                    </button>
                  </div>
                </div>
              ) : isLoadingQueue ? (
                <div className="first-visit-wrap" aria-hidden="true" />
              ) : bulkState.status !== 'running' && bulkState.failed === 0 ? (
                <div className="first-visit-wrap">
                  <div className="first-visit-card">
                    <h1 className="first-visit-title">Import your first invoices</h1>
                    <p className="first-visit-body">
                      Drop PDFs or photos of invoices here. FlowExtract reads each one, checks the tax and totals, and puts anything doubtful in Review.
                    </p>

                    <div className={`first-visit-dropzone ${isWindowDragOver ? 'drag-active' : ''}`}>
                      <span className="first-visit-drop-label">Drop files here</span>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() => firstVisitFileInputRef.current?.click()}
                      >
                        Choose files
                      </button>
                      <span className="first-visit-hint">PDF, PNG or JPG. Up to 50 at a time.</span>
                      <input
                        ref={firstVisitFileInputRef}
                        type="file"
                        multiple
                        accept=".pdf,.png,.jpg,.jpeg,.webp,.eml"
                        onChange={(e) => {
                          const files = e.target.files ? Array.from(e.target.files) : [];
                          if (files.length > 0) {
                            void startBulkUpload(files);
                          }
                          e.target.value = '';
                        }}
                        style={{ display: 'none' }}
                      />
                    </div>

                    <ol className="first-visit-steps">
                      <li><span className="num">1</span> Import</li>
                      <li><span className="num">2</span> Check what is flagged</li>
                      <li><span className="num">3</span> Export to Excel</li>
                    </ol>
                  </div>
                </div>
              ) : (
                <div className="first-visit-wrap first-visit-leaving">
                  <span style={{ color: 'var(--text-3)', fontSize: 'var(--fs-sm)' }}>
                    Importing your invoices...
                  </span>
                </div>
              )}

              {rightTab === 'ask' && !panelLayout.rightCollapsed && (
                <div className="right-pane-slot">
                  <div
                    role="separator"
                    aria-orientation="vertical"
                    aria-label="Resize review and Ask panel"
                    aria-valuenow={panelLayout.rightWidth}
                    aria-valuemin={RIGHT_MIN_PX}
                    aria-valuemax={RIGHT_MAX_PX}
                    tabIndex={0}
                    className={`panel-resizer right-resizer${draggingSide === 'right' ? ' active' : ''}`}
                    onPointerDown={(e) => startPanelDrag('right', e)}
                    onPointerMove={(e) => movePanelDrag('right', e)}
                    onPointerUp={(e) => endPanelDrag('right', e)}
                    onPointerCancel={(e) => endPanelDrag('right', e)}
                    onDoubleClick={() => resetPanelWidth('right')}
                    onKeyDown={(e) => handleSeparatorKeyDown('right', e)}
                    title="Drag to resize, double-click to reset"
                  />
                  <AuditDrawer
                    invoice={null}
                    tab={rightTab}
                    onTabChange={setRightTab}
                    onUpdated={handleInvoiceUpdated}
                    onSaveToast={() => showToast('Changes saved')}
                    onSelectInvoice={(id) => setSelectedId(id)}
                    onSelectDocId={handleSelectDocId}
                    askWorkspaceMeta={askWorkspaceMeta}
                    onRequestImport={() => firstVisitFileInputRef.current?.click()}
                    onShowQueueTab={(f) => setFilter(f)}
                    isCollapsed={panelLayout.rightCollapsed}
                    onToggleCollapse={toggleRightCollapsed}
                    onAnswerArrived={() => {
                      if (panelLayout.rightCollapsed) setAskUnread(true);
                    }}
                  />
                </div>
              )}
            </div>
          ) : (
            <>
              {/* Detail Header */}
              <header className="detail-head">
          <div className="crumbs">
            <nav aria-label="Breadcrumb" className="breadcrumb">
              <a
                href="#inbox"
                onClick={(e) => {
                  e.preventDefault();
                  setFilter('ALL');
                }}
              >
                Inbox
              </a>
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.4" />
              </svg>
              <span id="crumb-id" aria-current="page">
                {selectedId || '—'}
              </span>
            </nav>

            <div className="pager">
              <span id="pager-label">
                {currentIndex >= 0 && effectiveIds.length > 0
                  ? `${currentIndex + 1} of ${effectiveIds.length}`
                  : ''}
              </span>
              <button
                className="icon-btn"
                id="prev-doc"
                aria-label="Previous document (K)"
                title="Previous document (K)"
                disabled={currentIndex <= 0}
                onClick={handlePrevDoc}
              >
                <svg viewBox="0 0 16 16">
                  <path d="M4 10l4-4 4 4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
              <button
                className="icon-btn"
                id="next-doc"
                aria-label="Next document (J)"
                title="Next document (J)"
                disabled={currentIndex < 0 || currentIndex >= effectiveIds.length - 1}
                onClick={handleNextDoc}
              >
                <svg viewBox="0 0 16 16">
                  <path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
            </div>
          </div>

          <div className="title-row">
            <div className="title-main" id="title-main">
              <span
                className="vendor-mark lg"
                style={{ ['--h' as any]: getHue(vendorName) }}
                aria-hidden="true"
              >
                {getInitials(vendorName)}
              </span>
              <div className="title-text">
                <h2>
                  <span className="name">{vendorName}</span>
                  {currentInvoice?.rejected ? (
                    <span className="badge err" title={currentInvoice.rejection_reason || undefined}>Rejected</span>
                  ) : currentInvoice?.needs_review ? (
                    <span className="badge warn">Action required</span>
                  ) : currentInvoice?.human_reviewed ? (
                    <span className="badge ok">Approved</span>
                  ) : (
                    <span className="badge neutral">Passed checks</span>
                  )}
                </h2>
                <div className="title-sub">
                  #{invoiceNum} • {formatDisplayDate(currentInvoice?.invoice?.invoice_date)}
                  {isSelectedDocHidden && (
                    <span className="hidden-doc-pill">
                      <span>Hidden by current filters</span>
                      <button
                        type="button"
                        className="hidden-doc-btn"
                        onClick={handleShowInList}
                        aria-label="Relax filters and reveal this document in invoice queue"
                      >
                        Show in list
                      </button>
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div className="title-actions">
              {currentInvoice?.rejected ? (
                <>
                  <span className="action-hint warn">
                    {currentInvoice.rejection_reason ? `Rejected: ${currentInvoice.rejection_reason}` : 'Rejected'}
                  </span>
                  <button
                    className="btn btn-secondary btn-sm"
                    type="button"
                    id="restore-btn"
                    onClick={handleRestore}
                    title="Undo rejection and restore this document to the active review queue"
                  >
                    Restore to queue
                  </button>
                </>
              ) : currentInvoice?.human_reviewed || !currentInvoice?.needs_review ? (
                <>
                  <button
                    className="btn btn-secondary btn-sm"
                    type="button"
                    id="reject-btn"
                    onClick={() => {
                      setRejectionReason('');
                      setShowRejectDialog(true);
                    }}
                    title="Accidentally approved? Reject this bill"
                  >
                    Reject
                  </button>
                </>
              ) : (
                <>
                  <span className="action-hint warn" id="action-hint">
                    Action required
                  </span>
                  <button
                    className="btn btn-secondary btn-sm"
                    type="button"
                    id="reject-btn"
                    onClick={() => {
                      setRejectionReason('');
                      setShowRejectDialog(true);
                    }}
                  >
                    Reject
                  </button>
                  <button
                    className="btn btn-primary btn-sm"
                    type="button"
                    id="approve-btn"
                    onClick={handleApprove}
                  >
                    Approve <kbd className="kbd-inverse">A</kbd>
                  </button>
                </>
              )}
              {currentInvoice && (
                <button
                  className="icon-btn"
                  type="button"
                  id="delete-btn"
                  aria-label="Delete invoice"
                  title="Delete imported invoice"
                  onClick={() => setShowDeleteDialog(true)}
                  style={{ color: 'var(--text-3)' }}
                >
                  <svg viewBox="0 0 16 16" aria-hidden="true">
                    <path
                      d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.4"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
              )}
            </div>
          </div>
        </header>

        {/* Detail Body (Viewer + Data Panel / Right Rail) */}
        <div
          ref={detailBodyRef}
          className={`detail-body${panelLayout.rightCollapsed ? ' right-collapsed' : ''}`}
          id="detail-body"
          data-view="data"
          style={
            {
              '--right-panel-w': `${panelLayout.rightCollapsed ? RAIL_WIDTH_PX : panelLayout.rightWidth}px`,
            } as React.CSSProperties
          }
        >
          <Viewer invoice={currentInvoice} isLoading={isLoadingDetail} />
          {panelLayout.rightCollapsed ? (
            <aside className="panel-rail right-rail" aria-label="Collapsed right panel">
              <button
                type="button"
                className="rail-btn"
                onClick={() => expandRightToTab('review')}
                aria-expanded={false}
                aria-controls="right-audit-panel"
                aria-label="Open Review tab"
                title="Open Review tab (Ctrl/Cmd+Alt+B)"
              >
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <path d="M3 4.5h10M3 8h6M3 11.5h8" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </svg>
              </button>
              <button
                type="button"
                className="rail-btn"
                onClick={() => expandRightToTab('activity')}
                aria-expanded={false}
                aria-controls="right-audit-panel"
                aria-label="Open Activity tab"
                title="Open Activity tab"
              >
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
                  <path d="M8 5v3.2l2.2 1.3" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                </svg>
              </button>
              <button
                type="button"
                className="rail-btn"
                onClick={() => expandRightToTab('ask')}
                aria-expanded={false}
                aria-controls="right-audit-panel"
                aria-label="Open Ask Arc tab"
                title="Open Ask Arc tab (Ctrl/Cmd+J)"
              >
                <svg viewBox="0 0 16 16" aria-hidden="true">
                  <path d="M2.5 3.5h11a1 1 0 0 1 1 1v6.5a1 1 0 0 1-1 1H6l-3.5 2.5V4.5a1 1 0 0 1 1-1z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
                </svg>
                {askUnread && <span className="rail-unread-dot" aria-label="Unread answer" />}
              </button>
            </aside>
          ) : (
            <div className="right-pane-slot">
              <div
                role="separator"
                aria-orientation="vertical"
                aria-label="Resize review and Ask panel"
                aria-valuenow={panelLayout.rightWidth}
                aria-valuemin={RIGHT_MIN_PX}
                aria-valuemax={RIGHT_MAX_PX}
                tabIndex={0}
                className={`panel-resizer right-resizer${draggingSide === 'right' ? ' active' : ''}`}
                onPointerDown={(e) => startPanelDrag('right', e)}
                onPointerMove={(e) => movePanelDrag('right', e)}
                onPointerUp={(e) => endPanelDrag('right', e)}
                onPointerCancel={(e) => endPanelDrag('right', e)}
                onDoubleClick={() => resetPanelWidth('right')}
                onKeyDown={(e) => handleSeparatorKeyDown('right', e)}
                title="Drag to resize, double-click to reset"
              />
              <AuditDrawer
                invoice={currentInvoice}
                tab={rightTab}
                onTabChange={setRightTab}
                onUpdated={handleInvoiceUpdated}
                onSaveToast={() => showToast('Changes saved')}
                onSelectInvoice={(id) => setSelectedId(id)}
                onSelectDocId={handleSelectDocId}
                askWorkspaceMeta={askWorkspaceMeta}
                onRequestImport={() => firstVisitFileInputRef.current?.click()}
                onShowQueueTab={(f) => setFilter(f)}
                isCollapsed={panelLayout.rightCollapsed}
                onToggleCollapse={toggleRightCollapsed}
                onAnswerArrived={() => {
                  if (panelLayout.rightCollapsed) setAskUnread(true);
                }}
              />
            </div>
          )}
        </div>
            </>
          )}
      </section>
      </div>

      {/* Duplicate Approval Confirmation Modal */}
      {showDuplicateConfirm && currentInvoice && (
        <div
          className="dialog-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="dialog-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) setShowDuplicateConfirm(false);
          }}
        >
          <div className="dialog-card">
            <h3 id="dialog-title" className="dialog-title">Approve duplicate bill?</h3>
            <p className="dialog-body">
              This invoice shares the same invoice number with an existing bill from{' '}
              <b>{currentInvoice.invoice.vendor_name || 'this vendor'}</b>.
              Are you sure you want to approve this bill for settlement?
            </p>
            <div className="dialog-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setShowDuplicateConfirm(false)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={executeApproval}
              >
                Approve anyway
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Reject Invoice Modal */}
      {showRejectDialog && currentInvoice && (
        <div
          className="dialog-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reject-dialog-title"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setShowRejectDialog(false);
              setRejectionReason('');
            }
          }}
        >
          <div className="dialog-card">
            <h3 id="reject-dialog-title" className="dialog-title">Reject invoice</h3>
            <p className="dialog-body">
              Reject <b>#{currentInvoice.invoice.invoice_number || currentInvoice.id}</b> from{' '}
              <b>{currentInvoice.invoice.vendor_name || 'this vendor'}</b>.
              You can optionally select or type a reason for the audit record:
            </p>

            {/* Quick Reason Chips (Optional) */}
            <div className="reason-chips" role="group" aria-label="Quick rejection reasons">
              {[
                'Duplicate bill',
                'Incorrect amounts',
                'Unrecognized vendor',
                'Missing statutory details',
              ].map((reason) => (
                <button
                  key={reason}
                  type="button"
                  className={`chip ${rejectionReason === reason ? 'active' : ''}`}
                  onClick={() => setRejectionReason(rejectionReason === reason ? '' : reason)}
                >
                  {reason}
                </button>
              ))}
            </div>

            {/* Optional Reason Text Field */}
            <input
              type="text"
              className="dialog-input"
              placeholder="Or add custom note (optional)..."
              value={rejectionReason}
              onChange={(e) => setRejectionReason(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  executeRejection();
                }
              }}
            />

            <div className="dialog-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setShowRejectDialog(false);
                  setRejectionReason('');
                }}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ background: 'var(--err-fg)', borderColor: 'transparent', color: '#fff' }}
                onClick={executeRejection}
              >
                Reject invoice
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Delete Invoice Confirmation Modal */}
      {showDeleteDialog && currentInvoice && (
        <div
          className="dialog-overlay"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-dialog-title"
          onClick={(e) => {
            if (e.target === e.currentTarget && !isDeleting) {
              setShowDeleteDialog(false);
            }
          }}
        >
          <div className="dialog-card">
            <h3 id="delete-dialog-title" className="dialog-title">Delete invoice</h3>
            <p className="dialog-body">
              Permanently remove <b>#{currentInvoice.invoice.invoice_number || currentInvoice.id}</b> from{' '}
              <b>{currentInvoice.invoice.vendor_name || 'this vendor'}</b>? This deletes the extracted record, source file, and audit log.
            </p>
            <div className="dialog-actions">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setShowDeleteDialog(false)}
                disabled={isDeleting}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                style={{ background: 'var(--err-fg)', borderColor: 'transparent', color: '#fff' }}
                onClick={executeDelete}
                disabled={isDeleting}
              >
                {isDeleting ? 'Deleting...' : 'Delete'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Floating Toast Notification */}
      <div className={`toast ${toastMessage ? 'show' : ''}`} id="toast" role="status" aria-live="polite">
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <span>{toastMessage}</span>
      </div>
    </div>
  );
}

export default App;
