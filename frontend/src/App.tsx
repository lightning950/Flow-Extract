import { useState, useEffect, useCallback } from 'react';
import type { KPIs, InvoiceSummaryItem, InvoiceDetailResponse } from './types';
import { fetchMetrics, fetchInvoices, fetchInvoiceDetail } from './api/client';
import { Header } from './components/Header';
import { Queue } from './components/Queue';
import { Viewer } from './components/Viewer';
import { AuditDrawer } from './components/AuditDrawer';

export function App() {
  const [kpis, setKpis] = useState<KPIs | null>(null);
  const [invoices, setInvoices] = useState<InvoiceSummaryItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [currentInvoice, setCurrentInvoice] = useState<InvoiceDetailResponse | null>(null);
  const [isLoadingQueue, setIsLoadingQueue] = useState(true);
  const [isLoadingDetail, setIsLoadingDetail] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const [metricsData, invoicesData] = await Promise.all([
        fetchMetrics(),
        fetchInvoices(),
      ]);
      setKpis(metricsData);
      setInvoices(invoicesData);

      // Auto-select first needs-review invoice if nothing is selected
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

  // When selectedId changes, load the full invoice detail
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

  const handleInvoiceUpdated = (updated: InvoiceDetailResponse) => {
    setCurrentInvoice(updated);
    // Refresh queue & KPIs
    loadData();
  };

  return (
    <div className="flex flex-col h-screen w-screen overflow-hidden bg-slate-950 font-sans text-slate-100">
      <Header kpis={kpis} onRefresh={loadData} />

      <div className="flex flex-1 min-h-0 w-full overflow-hidden">
        {/* Left Pane: Master Document Queue (1-Click Selection) */}
        <Queue
          invoices={invoices}
          selectedId={selectedId}
          onSelect={(id) => setSelectedId(id)}
          isLoading={isLoadingQueue}
        />

        {/* Center Pane: Source Document Previewer */}
        <Viewer invoice={currentInvoice} isLoading={isLoadingDetail} />

        {/* Right Pane: Human-in-the-Loop Audit & Plain-English Compliance Banner */}
        <AuditDrawer
          invoice={currentInvoice}
          onUpdated={handleInvoiceUpdated}
        />
      </div>
    </div>
  );
}

export default App;
