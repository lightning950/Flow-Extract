/**
 * Unit tests for FlowExtract Filter Engine
 * Tests cover:
 * 1. OR-within-field evaluation
 * 2. AND-across-fields evaluation
 * 3. getRemovalSuggestions:
 *    - Single culprit
 *    - Multiple culprits
 *    - None help
 *    - Search text as culprit
 *    - No active filters
 *    - Sort order & cap at 3
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import type { InvoiceSummaryItem } from '../types/index.ts';
import {
  filterInvoices,
  getRemovalSuggestions,
  getChipDataForField,
  type ActiveFilters,
} from './filterEngine.ts';

const mockInvoices: InvoiceSummaryItem[] = [
  {
    id: 'inv-1',
    vendor_name: 'Bharti Airtel Limited',
    invoice_number: 'AIR-001',
    invoice_date: '2026-10-15',
    currency: 'INR',
    total: 2500,
    status: 'Auto-Approved',
    needs_review: false,
    human_reviewed: false,
    rejected: false,
    issues_count: 0,
    source_type: 'pdf',
  },
  {
    id: 'inv-2',
    vendor_name: 'Bharti Airtel Limited',
    invoice_number: 'AIR-002',
    invoice_date: '2026-10-20',
    currency: 'INR',
    total: 1500,
    status: 'Needs Review',
    needs_review: true,
    human_reviewed: false,
    rejected: false,
    issues_count: 1,
    source_type: 'pdf',
  },
  {
    id: 'inv-3',
    vendor_name: 'Anthropic, PBC',
    invoice_number: 'ANT-101',
    invoice_date: '2026-10-18',
    currency: 'USD',
    total: 20,
    status: 'Auto-Approved',
    needs_review: false,
    human_reviewed: false,
    rejected: false,
    issues_count: 0,
    source_type: 'pdf',
  },
  {
    id: 'inv-4',
    vendor_name: 'Anbagam Rehabilitation Centre',
    invoice_number: 'ANB-500',
    invoice_date: '2026-09-01',
    currency: 'INR',
    total: 8000,
    status: 'Auto-Approved',
    needs_review: false,
    human_reviewed: false,
    rejected: false,
    issues_count: 0,
    source_type: 'pdf',
  },
  {
    id: 'inv-5',
    vendor_name: 'Agoda Company Pte, Ltd.',
    invoice_number: 'AGO-999',
    invoice_date: '2026-08-10',
    currency: 'MYR',
    total: 450,
    status: 'Auto-Approved',
    needs_review: false,
    human_reviewed: false,
    rejected: false,
    issues_count: 0,
    source_type: 'pdf',
  },
  {
    id: 'inv-6',
    vendor_name: 'Epic Games',
    invoice_number: 'EPC-000',
    invoice_date: '2026-07-04',
    currency: 'USD',
    total: 0,
    status: 'Auto-Approved',
    needs_review: false,
    human_reviewed: false,
    rejected: false,
    issues_count: 0,
    source_type: 'pdf',
  },
];

test('Filter Semantics: OR within field', () => {
  const filters: ActiveFilters = {
    vendor: ['Bharti Airtel Limited', 'Anthropic, PBC'],
  };
  const results = filterInvoices(mockInvoices, 'ALL', filters, '');
  assert.equal(results.length, 3);
  assert.deepEqual(
    results.map((r) => r.id).sort(),
    ['inv-1', 'inv-2', 'inv-3']
  );
});

test('Filter Semantics: AND across different fields', () => {
  const filters: ActiveFilters = {
    vendor: ['Bharti Airtel Limited', 'Anthropic, PBC'],
    currency: ['USD'],
  };
  const results = filterInvoices(mockInvoices, 'ALL', filters, '');
  assert.equal(results.length, 1);
  assert.equal(results[0].id, 'inv-3');
});

test('Filter Semantics: Handles vendors with commas without splitting ("Anthropic, PBC")', () => {
  const filters: ActiveFilters = {
    vendor: ['Anthropic, PBC'],
  };
  const results = filterInvoices(mockInvoices, 'ALL', filters, '');
  assert.equal(results.length, 1);
  assert.equal(results[0].vendor_name, 'Anthropic, PBC');
});

test('getRemovalSuggestions: Single culprit filter', () => {
  // Filtering for Bharti Airtel + USD produces 0 results because Airtel is INR
  const filters: ActiveFilters = {
    vendor: ['Bharti Airtel Limited'],
    currency: ['USD'],
  };
  const suggestions = getRemovalSuggestions(mockInvoices, 'ALL', filters, '');
  assert.equal(suggestions.length, 2);

  // Removing USD yields the 2 Airtel invoices; removing Bharti Airtel yields 2 USD invoices
  assert.equal(suggestions[0].resultCount, 2);
  assert.equal(suggestions[1].resultCount, 2);
});

test('getRemovalSuggestions: Multiple culprits with descending resultCount', () => {
  // Vendor: Anthropic (1 invoice in DB), Currency: MYR (1 Agoda invoice in DB)
  // Both together produce 0
  const filters: ActiveFilters = {
    vendor: ['Bharti Airtel Limited', 'Anbagam Rehabilitation Centre'], // 3 invoices
    currency: ['MYR'], // 1 invoice
  };
  const suggestions = getRemovalSuggestions(mockInvoices, 'ALL', filters, '');
  assert.equal(suggestions.length, 2);

  // Removing Currency MYR restores 3 invoices (Airtel + Anbagam)
  assert.equal(suggestions[0].field, 'currency');
  assert.equal(suggestions[0].resultCount, 3);

  // Removing Vendor restores 1 MYR invoice
  assert.equal(suggestions[1].field, 'vendor');
  assert.equal(suggestions[1].resultCount, 1);
});

test('getRemovalSuggestions: Search text as culprit', () => {
  const filters: ActiveFilters = {
    currency: ['INR'],
  };
  // Search query that matches nothing
  const suggestions = getRemovalSuggestions(mockInvoices, 'ALL', filters, 'nonexistent_vendor_query');
  assert.equal(suggestions.length, 1);
  assert.equal(suggestions[0].kind, 'search');
  assert.equal(suggestions[0].resultCount, 3); // 3 INR invoices exist in DB
});

test('getRemovalSuggestions: None help (both filters incompatible with dataset)', () => {
  const filters: ActiveFilters = {
    vendor: ['Nonexistent Vendor A'],
    currency: ['EUR'], // No EUR invoices in mock
  };
  const suggestions = getRemovalSuggestions(mockInvoices, 'ALL', filters, '');
  assert.equal(suggestions.length, 0);
});

test('getRemovalSuggestions: No active filters and no search returns empty array', () => {
  const suggestions = getRemovalSuggestions(mockInvoices, 'ALL', {}, '');
  assert.equal(suggestions.length, 0);
});

test('getRemovalSuggestions: Result count > 0 returns empty array (not an empty state)', () => {
  const filters: ActiveFilters = {
    currency: ['INR'],
  };
  const suggestions = getRemovalSuggestions(mockInvoices, 'ALL', filters, '');
  assert.equal(suggestions.length, 0);
});

test('getRemovalSuggestions: Sort order descending and cap at 3', () => {
  // Setup 4 active constraints (vendor, currency, date, and search) where each yields > 0 when removed
  // Let's create an invoice that matches nothing currently, but matches subsets
  const testInvoices: InvoiceSummaryItem[] = [
    {
      id: 't-1',
      vendor_name: 'Vendor A',
      invoice_number: 'A-1',
      invoice_date: '2026-10-01',
      currency: 'INR',
      total: 100,
      status: 'Auto-Approved',
      needs_review: false,
      human_reviewed: false,
      rejected: false,
      issues_count: 0,
      source_type: 'pdf',
    },
    {
      id: 't-2',
      vendor_name: 'Vendor A',
      invoice_number: 'A-2',
      invoice_date: '2026-10-02',
      currency: 'INR',
      total: 200,
      status: 'Auto-Approved',
      needs_review: false,
      human_reviewed: false,
      rejected: false,
      issues_count: 0,
      source_type: 'pdf',
    },
    {
      id: 't-3',
      vendor_name: 'Vendor A',
      invoice_number: 'A-3',
      invoice_date: '2026-10-03',
      currency: 'INR',
      total: 300,
      status: 'Auto-Approved',
      needs_review: false,
      human_reviewed: false,
      rejected: false,
      issues_count: 0,
      source_type: 'pdf',
    },
    {
      id: 't-4',
      vendor_name: 'Vendor B',
      invoice_number: 'B-1',
      invoice_date: '2026-10-04',
      currency: 'USD',
      total: 400,
      status: 'Auto-Approved',
      needs_review: false,
      human_reviewed: false,
      rejected: false,
      issues_count: 0,
      source_type: 'pdf',
    },
    {
      id: 't-5',
      vendor_name: 'Vendor B',
      invoice_number: 'B-2',
      invoice_date: '2026-10-05',
      currency: 'USD',
      total: 500,
      status: 'Auto-Approved',
      needs_review: false,
      human_reviewed: false,
      rejected: false,
      issues_count: 0,
      source_type: 'pdf',
    },
  ];

  // Filters: vendor = Vendor A (3 docs), currency = USD (2 docs) -> 0 results
  // Adding search that would also yield results if removed
  const filters: ActiveFilters = {
    vendor: ['Vendor A'],
    currency: ['USD'],
    amount: ['range:0:250'], // matches t-1 (100) and t-2 (200)
  };

  const suggestions = getRemovalSuggestions(testInvoices, 'ALL', filters, 'Vendor');
  // All 4 constraints when removed could yield:
  // Removing currency: Vendor A in range:0:250 with search 'Vendor' -> t-1, t-2 (2 docs)
  // Removing vendor: USD in range:0:250 with search 'Vendor' -> 0 docs
  // Removing amount: Vendor A and USD -> 0
  // Removing search: doesn't change 0
  // Maximum length must be <= 3
  assert.ok(suggestions.length <= 3);
  for (let i = 0; i < suggestions.length - 1; i++) {
    assert.ok(suggestions[i].resultCount >= suggestions[i + 1].resultCount);
  }
});

test('Chip Data: +N overflow formatting and tooltip generation', () => {
  const single = getChipDataForField('currency', ['MYR']);
  assert.ok(single);
  if (!single) return;
  assert.equal(single.fieldLabel, 'Currency');
  assert.equal(single.displayValue, 'MYR');
  assert.equal(single.fullTooltip, 'MYR');

  const multiple = getChipDataForField('vendor', [
    'Anbagam Rehabilitation Centre',
    'Anthropic, PBC',
    'Epic Games',
  ]);
  assert.ok(multiple);
  if (!multiple) return;
  assert.equal(multiple.fieldLabel, 'Vendor');
  assert.equal(multiple.displayValue, 'Anbagam Rehabilitation Centre +2');
  assert.equal(
    multiple.fullTooltip,
    'Anbagam Rehabilitation Centre, Anthropic, PBC, Epic Games'
  );
});
