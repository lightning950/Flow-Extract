export interface LineItem {
  description: string;
  quantity?: number | null;
  unit_price?: number | null;
  total?: number | null;
  grouped_with?: string | null;
  pre_tax_amount?: number | null;
  tax_amount?: number | null;
  gl_category?: string | null;
}

export interface HumanizedIssue {
  check?: string;
  category: string;
  field: string;
  title: string;
  what_is_wrong: string;
  action_needed: string;
  severity: 'CRITICAL' | 'WARNING';
  raw_code: string;
  match_id?: string;
}

export interface InvoiceData {
  document_id?: string | null;
  vendor_name?: string | null;
  invoice_date?: string | null;
  raw_invoice_date?: string | null;
  invoice_number?: string | null;
  currency?: string | null;
  pricing_structure?: string | null;
  document_type?: string | null;
  gl_category?: string | null;
  buyer_gstin?: string | null;
  place_of_supply?: string | null;
  subtotal?: number | null;
  discount?: number | null;
  tax?: number | null;
  rounding_or_fees?: number | null;
  total?: number | null;
  vendor_gstin?: string | null;
  customer_gstin?: string | null;
  cgst?: number | null;
  sgst?: number | null;
  igst?: number | null;
  line_items: LineItem[];
}

export interface InvoiceSummaryItem {
  id: string;
  document_id?: string | null;
  vendor_name: string;
  invoice_number: string;
  invoice_date?: string | null;
  raw_invoice_date?: string | null;
  imported_at?: string | null;
  currency: string;
  total: number | null;
  discount?: number | null;
  rounding_or_fees?: number | null;
  gl_category?: string | null;
  buyer_gstin?: string | null;
  place_of_supply?: string | null;
  gst_check?: string | null;
  status: string;
  needs_review: boolean;
  human_reviewed: boolean;
  rejected?: boolean;
  rejection_reason?: string | null;
  issues_count: number;
  low_confidence_count?: number;
  medium_confidence_count?: number;
  vendor_gstin?: string | null;
  customer_gstin?: string | null;
  source_type: string;
  is_duplicate?: boolean;
}

export interface KPIs {
  total_docs: number;
  needs_review: number;
  auto_approved: number;
  rejected_count?: number;
  stp_rate: number;
  total_spend_inr: number;
  total_spend_usd: number;
}

export interface FieldConfidence {
  field: string;
  confidence: string;
  reason?: string | null;
}

export interface ConfidenceNote {
  field: string;
  title: string;
  message: string;
  action: string;
}

export interface InvoiceDetailResponse {
  id: string;
  document_id?: string | null;
  source_file: string | null;
  source_type: string;
  pages_count: number;
  email_text: string | null;
  invoice: InvoiceData;
  gst_check?: string | null;
  needs_review: boolean;
  human_reviewed: boolean;
  rejected?: boolean;
  rejection_reason?: string | null;
  rejected_at?: string | null;
  imported_at?: string | null;
  model_used?: string | null;
  validation_issues: any[];
  humanized_issues: HumanizedIssue[];
  confidence_notes: ConfidenceNote[];
  field_confidences?: FieldConfidence[];
}

export type AuditEventType =
  | 'received'
  | 'extracted'
  | 'validated'
  | 'rejected'
  | 'restored'
  | 'approved'
  | 'confidence_cleared'
  | 'note_added';

export interface ConfidenceClearedField {
  name: string;
  action: 'confirmed' | 'corrected';
  before?: string | null;
  after?: string | null;
  confidence?: string;
}

export interface AuditRuleResult {
  rule_id: string;
  passed: boolean;
  message: string;
}

export interface AuditEvent {
  id: string;
  invoice_id: string;
  type: AuditEventType;
  ts: string;
  actor: 'system' | 'local user';
  payload: {
    source_file?: string;
    model_used?: string;
    fallbacks_tried?: number;
    rules?: AuditRuleResult[];
    issues_count?: number;
    reason?: string | null;
    text?: string;
    backfilled?: boolean;
    [key: string]: any;
  };
}

export type DateBasis = 'invoice_date' | 'imported_at';
export type DatePreset = 'all' | 'this_month' | 'last_month' | 'last_3_months' | 'custom';

export interface ChatToolCall {
  name: string;
  args: Record<string, any>;
}

export interface ChatRow {
  document_id: string;
  doc_id?: string;
  invoice_id: string;
  invoice_number?: string;
  vendor: string;
  date: string;
  subtotal?: number;
  cgst?: number;
  sgst?: number;
  igst?: number;
  tax_total?: number;
  total: number | null;
  currency: string;
}

export interface ChatRowsTotals {
  count: number;
  subtotal: number;
  cgst: number;
  sgst: number;
  igst: number;
  tax_total: number;
  total: number;
  currency: string;
}

export type ChatResponseKind =
  | 'answer'
  | 'empty_workspace'
  | 'no_valid_invoices'
  | 'indexing'
  | 'greeting'
  | 'off_topic'
  | 'no_results'
  | 'error';

export interface ChatOutcome {
  type: 'matched' | 'review' | null;
  fields: string[];
  count: number;
  doc_ids: string[];
  kind?: string;
}

export interface InvoiceCardData {
  doc_id: string;
  invoice_number?: string | null;
  vendor?: string | null;
  date?: string | null;
  gl_category?: string | null;
  currency?: string;
  subtotal?: number | null;
  discount?: number | null;
  cgst?: number | null;
  sgst?: number | null;
  igst?: number | null;
  tax_total?: number | null;
  rounding_or_fees?: number | null;
  total?: number | null;
  vendor_gstin?: string | null;
  buyer_gstin?: string | null;
  status?: string;
  needs_review?: boolean;
  rejected?: boolean;
}

export interface ChatResponse {
  kind?: ChatResponseKind;
  answer: string;
  tool_calls: ChatToolCall[];
  sources: string[];
  rows?: ChatRow[];
  rows_totals?: ChatRowsTotals | null;
  report?: Record<string, any> | null;
  invoice_card?: InvoiceCardData | null;
  outcome?: ChatOutcome | null;
  complete?: boolean;
  total_ms?: number;
  counts?: { rejected: number; duplicates: number };
  done?: number;
  total?: number;
  error_code?: string;
  used_context?: boolean;
  cached?: boolean;
  conversation_id?: string;
  suggestions?: SuggestionChip[];
}

export interface SuggestionChip {
  label: string;
  prompt: string;
  intent_key?: string;
  params?: Record<string, any>;
  action?: 'open_doc' | 'export_audit';
  doc_id?: string;
  score?: number;
}

export interface SinceLastVisitDelta {
  taken_at?: string;
  invoice_delta: number;
  review_delta: number;
  mismatch_delta: number;
  invoice_count: number;
  needs_review_count: number;
  mismatch_count: number;
}

export interface SuggestionsPayload {
  start_chips: SuggestionChip[];
  followups: SuggestionChip[];
  since_last_visit: SinceLastVisitDelta | null;
  continue_chat: ConversationSummary | null;
  personalization_enabled: boolean;
}

export interface UsageMemorySummary {
  personalization_enabled: boolean;
  top_intents: Array<{ intent: string; count: number }>;
  frequent_vendors: Array<{ vendor: string; count: number }>;
  frequent_categories: Array<{ category: string; count: number }>;
  last_visit_at: string | null;
  event_count: number;
}

export interface ConversationSummary {
  id: string;
  title: string;
  title_source: 'auto' | 'user';
  created_at: string;
  updated_at: string;
  message_count: number;
  preview: string;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  kind?: ChatResponseKind;
  toolCalls?: ChatToolCall[];
  sources?: string[];
  rows?: ChatRow[];
  rowsTotals?: ChatRowsTotals | null;
  report?: Record<string, any> | null;
  invoiceCard?: InvoiceCardData | null;
  error?: boolean;
  complete?: boolean;
  totalMs?: number;
  counts?: { rejected: number; duplicates: number };
  done?: number;
  total?: number;
  questionText?: string;
  loaderStatus?: 'working' | 'done' | 'error';
  outcome?: ChatOutcome | null;
}

export interface FilterState {
  dateBasis: DateBasis;
  datePreset: DatePreset;
  customStartDate: string;
  customEndDate: string;
  vendors: string[];
  currency: string;
  minAmount: string;
  maxAmount: string;
}

export const DEFAULT_FILTER_STATE: FilterState = {
  dateBasis: 'invoice_date',
  datePreset: 'all',
  customStartDate: '',
  customEndDate: '',
  vendors: [],
  currency: 'ALL',
  minAmount: '',
  maxAmount: '',
};

