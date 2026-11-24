import { describe, it } from 'node:test';
import assert from 'node:assert';
import { getExportButtonState } from './exportState.ts';

describe('Export Button State Logic', () => {
  const TOTAL_INVOICES = 49;

  it('Case 1: Full list (nothing filtered) renders plain button', () => {
    // When visibleIds contains all 49 IDs
    const allIds = Array.from({ length: 49 }, (_, i) => `inv_${i}`);
    const state = getExportButtonState(allIds, TOTAL_INVOICES);

    assert.strictEqual(state.mode, 'full');
    assert.strictEqual(state.isFiltered, false);
    assert.strictEqual(state.visibleCount, 49);
    assert.strictEqual(state.totalCount, 49);
    assert.strictEqual(state.label, 'Export Excel');
    assert.strictEqual(state.tooltip, 'Export accounting summary and itemized lines to Microsoft Excel (.xlsx)');
  });

  it('Case 1b: Initial load before queue mount (visibleIds is null) treats as full list', () => {
    const state = getExportButtonState(null, TOTAL_INVOICES);

    assert.strictEqual(state.mode, 'full');
    assert.strictEqual(state.isFiltered, false);
    assert.strictEqual(state.visibleCount, 49);
  });

  it('Case 2: Filtered via search or filter chips renders split button with count', () => {
    // E.g., 3 matching invoices
    const filteredIds = ['inv_1', 'inv_2', 'inv_3'];
    const state = getExportButtonState(filteredIds, TOTAL_INVOICES);

    assert.strictEqual(state.mode, 'filtered');
    assert.strictEqual(state.isFiltered, true);
    assert.strictEqual(state.visibleCount, 3);
    assert.strictEqual(state.totalCount, 49);
    assert.strictEqual(state.tooltip, 'Export 3 filtered invoices to Microsoft Excel (.xlsx)');
  });

  it('Case 2b: Rejected-tab-only case (no filter chip active, but on Rejected tab with 5 docs) counts as filtered', () => {
    // As explicitly required: "'Filtered' means visibleIds.length < total invoices, not 'a filter chip is active'. A tab like Rejected with no filters also counts as filtered."
    const rejectedIds = ['inv_rej_1', 'inv_rej_2', 'inv_rej_3', 'inv_rej_4', 'inv_rej_5'];
    const state = getExportButtonState(rejectedIds, TOTAL_INVOICES);

    assert.strictEqual(state.mode, 'filtered');
    assert.strictEqual(state.isFiltered, true);
    assert.strictEqual(state.visibleCount, 5);
    assert.strictEqual(state.totalCount, 49);
    assert.strictEqual(state.tooltip, 'Export 5 filtered invoices to Microsoft Excel (.xlsx)');
  });

  it('Case 2c: Exactly 1 filtered invoice has proper singular grammar', () => {
    const singleId = ['inv_single'];
    const state = getExportButtonState(singleId, TOTAL_INVOICES);

    assert.strictEqual(state.mode, 'filtered');
    assert.strictEqual(state.visibleCount, 1);
    assert.strictEqual(state.tooltip, 'Export 1 filtered invoice to Microsoft Excel (.xlsx)');
  });

  it('Case 3: Zero results matching renders disabled button with count 0', () => {
    const emptyIds: string[] = [];
    const state = getExportButtonState(emptyIds, TOTAL_INVOICES);

    assert.strictEqual(state.mode, 'zero');
    assert.strictEqual(state.isFiltered, true);
    assert.strictEqual(state.visibleCount, 0);
    assert.strictEqual(state.tooltip, 'No documents match current filters');
  });
});
