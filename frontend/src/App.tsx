import { useState, useEffect, useCallback, useMemo } from 'react';
import type { KPIs, InvoiceSummaryItem, InvoiceDetailResponse } from './types';
import { fetchMetrics, fetchInvoices, fetchInvoiceDetail, saveInvoiceCorrection } from './api/client';
import { Sidebar } from './components/Sidebar';
import { Queue } from './components/Queue';
import { Viewer } from './components/Viewer';
import { AuditDrawer } from './components/AuditDrawer';
import { getInitials, getHue } from './utils/format';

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

  // Sync theme with data-theme attribute on root
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
  }, [theme]);

  const toggleTheme = () => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  };

  const showToast = (msg: string) => {
    setToastMessage(msg);
    setTimeout(() => {
      setToastMessage(null);
    }, 2800);
  };

  const loadData = useCallback(async () => {
    try {
      const [metricsData, invoicesData] = await Promise.all([
        fetchMetrics(),
        fetchInvoices(),
      ]);
      setKpis(metricsData);
      setInvoices(invoicesData);

      if (invoicesData.length > 0 && !selectedId) {
        const priorityDoc =
          invoicesData.find((i) => i.needs_review) || invoicesData[0];
        setSelectedId(priorityDoc.id);
      }
    } catch (err) {
      console.error('Failed to load initial data:', err);
    } finally {
      setIsLoadingQueue(false);
    }
  }, [selectedId]);

  useEffect(() => {
    loadData();
  }, [loadData]);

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

  // Keyboard navigation: J (next), K (prev), A (approve)
  const currentIndex = useMemo(() => {
    return invoices.findIndex((i) => i.id === selectedId);
  }, [invoices, selectedId]);

  const handleNextDoc = useCallback(() => {
    if (currentIndex >= 0 && currentIndex < invoices.length - 1) {
      setSelectedId(invoices[currentIndex + 1].id);
    }
  }, [currentIndex, invoices]);

  const handlePrevDoc = useCallback(() => {
    if (currentIndex > 0) {
      setSelectedId(invoices[currentIndex - 1].id);
    }
  }, [currentIndex, invoices]);

  const handleApprove = async () => {
    if (!currentInvoice) return;
    try {
      await saveInvoiceCorrection(currentInvoice.id, currentInvoice.invoice, true);
      setCurrentInvoice({
        ...currentInvoice,
        needs_review: false,
        human_reviewed: true,
        humanized_issues: [],
      });
      showToast('Invoice approved & marked verified');
      loadData();
    } catch (e) {
      console.error('Failed to approve invoice:', e);
    }
  };

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // Don't capture when typing in inputs/textareas
      const tag = (e.target as HTMLElement)?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea') return;

      if (e.key === 'j' || e.key === 'J') {
        e.preventDefault();
        handleNextDoc();
      } else if (e.key === 'k' || e.key === 'K') {
        e.preventDefault();
        handlePrevDoc();
      } else if (e.key === 'a' || e.key === 'A') {
        e.preventDefault();
        handleApprove();
      } else if (e.key === '/') {
        e.preventDefault();
        document.getElementById('search-input')?.focus();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleNextDoc, handlePrevDoc, currentInvoice]);

  const handleInvoiceUpdated = (updated: InvoiceDetailResponse) => {
    setCurrentInvoice(updated);
    showToast('Corrections saved');
    loadData();
  };

  const vendorName = currentInvoice?.invoice?.vendor_name || 'Document Detail';
  const invoiceNum = currentInvoice?.invoice?.invoice_number || 'UNKNOWN';

  return (
    <div className="app" id="app">
      {/* Column 1: Sidebar */}
      <Sidebar
        kpis={kpis}
        activeFilter={filter}
        onSelectFilter={(f) => setFilter(f)}
        theme={theme}
        onToggleTheme={toggleTheme}
      />

      {/* Column 2: Inbox List */}
      <Queue
        invoices={invoices}
        kpis={kpis}
        selectedId={selectedId}
        onSelect={(id) => setSelectedId(id)}
        isLoading={isLoadingQueue}
        filter={filter}
        onFilterChange={(f) => setFilter(f)}
      />

      {/* Column 3: Document & Extracted Data Detail */}
      <section className="detail" aria-label="Document">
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
                {currentIndex >= 0 ? `${currentIndex + 1} of ${invoices.length}` : ''}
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
                disabled={currentIndex >= invoices.length - 1}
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
                  {currentInvoice?.needs_review ? (
                    <span className="badge warn">Action required</span>
                  ) : currentInvoice?.human_reviewed ? (
                    <span className="badge ok">Approved</span>
                  ) : (
                    <span className="badge neutral">Passed checks</span>
                  )}
                </h2>
                <div className="title-sub">
                  #{invoiceNum} • {currentInvoice?.invoice?.invoice_date || '—'}
                </div>
              </div>
            </div>

            <div className="title-actions">
              <span className={`action-hint ${currentInvoice?.needs_review ? 'warn' : ''}`} id="action-hint">
                {currentInvoice?.needs_review ? 'Action required' : 'Ready to settle'}
              </span>
              <button
                className="btn btn-secondary"
                type="button"
                id="reject-btn"
                onClick={() => showToast('Invoice flagged for rejection')}
              >
                Reject
              </button>
              <button
                className="btn btn-primary"
                type="button"
                id="approve-btn"
                onClick={handleApprove}
              >
                Approve <kbd className="kbd-inverse">A</kbd>
              </button>
            </div>
          </div>
        </header>

        {/* Detail Body (Viewer + Data Panel) */}
        <div className="detail-body" id="detail-body" data-view="data">
          <Viewer invoice={currentInvoice} isLoading={isLoadingDetail} />
          <AuditDrawer
            invoice={currentInvoice}
            onUpdated={handleInvoiceUpdated}
            onSaveToast={() => showToast('Changes saved')}
          />
        </div>
      </section>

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
