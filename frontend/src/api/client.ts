import axios from 'axios';
import type { KPIs, InvoiceSummaryItem, InvoiceDetailResponse, InvoiceData, AuditEvent, FieldConfidence, ConfidenceNote, ChatResponse } from '../types';

const api = axios.create({
  baseURL: '/api',
  timeout: 15000,
});

export const fetchMetrics = async (): Promise<KPIs> => {
  const { data } = await api.get<KPIs>('/metrics');
  return data;
};

export const fetchInvoices = async (filterStatus?: string, search?: string): Promise<InvoiceSummaryItem[]> => {
  const params: Record<string, string> = {};
  if (filterStatus && filterStatus !== 'ALL') {
    params.filter_status = filterStatus.toLowerCase();
  }
  if (search && search.trim()) {
    params.search = search.trim();
  }
  const { data } = await api.get<InvoiceSummaryItem[]>('/invoices', { params });
  return data;
};

export const fetchInvoiceDetail = async (id: string): Promise<InvoiceDetailResponse> => {
  const { data } = await api.get<InvoiceDetailResponse>(`/invoices/${id}`);
  return data;
};

export const fetchInvoiceEvents = async (id: string): Promise<AuditEvent[]> => {
  const { data } = await api.get<AuditEvent[]>(`/invoices/${id}/events`);
  return data;
};

export const addInvoiceNote = async (id: string, text: string): Promise<AuditEvent> => {
  const { data } = await api.post<AuditEvent>(`/invoices/${id}/notes`, { text });
  return data;
};

export const saveInvoiceCorrection = async (
  id: string,
  invoiceData: InvoiceData,
  approve?: boolean,
  confirmedFields?: string[]
): Promise<{
  status: string;
  needs_review: boolean;
  human_reviewed: boolean;
  invoice: InvoiceData;
  humanized_issues: any[];
  field_confidences?: FieldConfidence[];
  confidence_notes?: ConfidenceNote[];
}> => {
  const payload = {
    ...invoiceData,
    ...(approve ? { __approve: true } : {}),
    ...(confirmedFields && confirmedFields.length > 0 ? { confirmed_fields: confirmedFields } : {}),
  };
  const { data } = await api.post(`/invoices/${id}`, payload);
  return data;
};

export const rejectInvoice = async (id: string, reason?: string): Promise<InvoiceDetailResponse> => {
  const { data } = await api.post<InvoiceDetailResponse>(`/invoices/${id}/reject`, { reason });
  return data;
};

export const restoreInvoice = async (id: string): Promise<InvoiceDetailResponse> => {
  const { data } = await api.post<InvoiceDetailResponse>(`/invoices/${id}/restore`);
  return data;
};

export const deleteInvoice = async (id: string): Promise<{ status: string; id: string }> => {
  const { data } = await api.delete<{ status: string; id: string }>(`/invoices/${id}`);
  return data;
};

export const getPreviewUrl = (id: string, page = 0): string => {
  return `/api/invoices/${id}/preview?page=${page}&t=${Date.now()}`;
};

export const getExportUrl = (): string => {
  return '/api/export';
};


export const getExportExcelUrl = (): string => {
  return '/api/export/excel';
};

export interface ExportExcelPayload {
  ids?: string[];
  search?: string;
  filters?: Record<string, any>;
}

export const exportExcel = async (payload?: ExportExcelPayload): Promise<void> => {
  const response = await api.post('/export/excel', payload || {}, {
    responseType: 'blob',
  });

  let filename = 'invoices_export.xlsx';
  const disposition = response.headers['content-disposition'];
  if (disposition && typeof disposition === 'string' && disposition.includes('filename=')) {
    const match = disposition.match(/filename="?([^"]+)"?/);
    if (match && match[1]) {
      filename = match[1];
    }
  }

  const blob = new Blob([response.data], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  });
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
};

export const uploadInvoiceFile = async (file: File): Promise<InvoiceDetailResponse> => {
  const formData = new FormData();
  formData.append('file', file);
  // Do NOT set Content-Type header manually: Axios automatically attaches
  // the required multipart boundary when passing FormData.
  const { data } = await api.post<InvoiceDetailResponse>('/invoices/upload', formData, {
    timeout: 120000, // LLM extraction can take up to 30-45s
  });
  return data;
};

export const askInvoices = async (
  message: string,
  history: Array<{ role: string; content: string }> = [],
  signal?: AbortSignal
): Promise<ChatResponse> => {
  const { data } = await api.post<ChatResponse>(
    '/chat',
    { message, history },
    { timeout: 60000, signal }
  );
  return data;
};
