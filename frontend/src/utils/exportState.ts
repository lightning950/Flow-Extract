export interface ExportButtonState {
  mode: 'full' | 'filtered' | 'zero';
  isFiltered: boolean;
  visibleCount: number;
  totalCount: number;
  label: string;
  tooltip: string;
}

/**
 * Computes the visual and operational state for the TopNav export button.
 * "Filtered" strictly means visibleCount < totalInvoices (e.g. active filters, search, or tab selection like Rejected).
 */
export function getExportButtonState(
  visibleIds: string[] | null | undefined,
  totalInvoices: number
): ExportButtonState {
  const visibleCount = visibleIds !== null && visibleIds !== undefined ? visibleIds.length : totalInvoices;
  const isZero = totalInvoices > 0 && visibleCount === 0;
  const isFiltered = totalInvoices > 0 && visibleCount < totalInvoices;

  if (isZero) {
    return {
      mode: 'zero',
      isFiltered: true,
      visibleCount: 0,
      totalCount: totalInvoices,
      label: 'Export Excel',
      tooltip: 'No documents match current filters',
    };
  }

  if (isFiltered) {
    return {
      mode: 'filtered',
      isFiltered: true,
      visibleCount,
      totalCount: totalInvoices,
      label: 'Export Excel',
      tooltip: `Export ${visibleCount} filtered invoice${visibleCount === 1 ? '' : 's'} to Microsoft Excel (.xlsx)`,
    };
  }

  return {
    mode: 'full',
    isFiltered: false,
    visibleCount: totalInvoices,
    totalCount: totalInvoices,
    label: 'Export Excel',
    tooltip: 'Export accounting summary and itemized lines to Microsoft Excel (.xlsx)',
  };
}
