export const getInitials = (name?: string | null): string => {
  if (!name) return 'AP';
  const clean = name.replace(/[^A-Za-z ]/g, '').trim();
  const parts = clean.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return 'AP';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[1][0]).toUpperCase();
};

export const getHue = (name?: string | null): number => {
  if (!name) return 210;
  return [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
};

export const formatMoney = (val: number | null | undefined, cur?: string | null): string => {
  if (val === null || val === undefined) return '—';
  const isNeg = val < 0;
  const abs = Math.abs(val);
  const symbol = cur === 'USD' ? '$' : cur === 'MYR' ? 'RM ' : '₹';
  const formatted = abs.toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${isNeg ? '−' : ''}${symbol}${formatted}`;
};

const MONTH_NAMES = [
  'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
];

const MONTH_FULL_NAMES = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];

/**
 * Extracts human-readable month group key ("October 2026") from ISO date string
 * using pure string regex to avoid timezone-induced month shifts.
 */
export const getMonthGroupHeader = (dateStr?: string | null): string => {
  if (!dateStr || typeof dateStr !== 'string') return 'No date';
  const clean = dateStr.trim();
  const match = clean.match(/^(\d{4})[/-](\d{1,2})/);
  if (!match) return 'No date';

  const year = match[1];
  const monthNum = parseInt(match[2], 10);
  if (isNaN(monthNum) || monthNum < 1 || monthNum > 12) return 'No date';

  return `${MONTH_FULL_NAMES[monthNum - 1]} ${year}`;
};

export const formatDisplayDate = (dateStr?: string | null): string => {
  if (!dateStr || dateStr.trim() === '—' || dateStr.trim() === '') return '—';
  const ts = parseInvoiceTimestamp(dateStr);
  if (!ts || isNaN(ts)) return dateStr;

  const d = new Date(ts);
  const day = d.getDate();
  const month = MONTH_NAMES[d.getMonth()];
  const year = d.getFullYear();
  return `${day} ${month} ${year}`;
};

export const formatDateTime = (dateStr?: string | null): string => {
  if (!dateStr || dateStr.trim() === '' || dateStr.trim() === '—') return '—';
  const d = new Date(dateStr);
  if (isNaN(d.getTime())) return dateStr;

  const day = d.getDate();
  const month = MONTH_NAMES[d.getMonth()];
  const year = d.getFullYear();
  const hours = String(d.getHours()).padStart(2, '0');
  const minutes = String(d.getMinutes()).padStart(2, '0');
  return `${day} ${month} ${year}, ${hours}:${minutes}`;
};

export const formatRelativeTime = (dateStr?: string | null): string => {
  if (!dateStr) return '';
  const d = new Date(dateStr);
  if (isNaN(d.getTime())) return '';

  const now = Date.now();
  const diffSec = Math.floor((now - d.getTime()) / 1000);
  if (diffSec < 60) return 'just now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 30) return `${diffDays}d ago`;
  return formatDisplayDate(dateStr);
};

export const formatDate = (dateStr?: string | null): string => {
  return formatDisplayDate(dateStr);
};

export const parseInvoiceTimestamp = (dateStr?: string | null): number => {
  if (!dateStr || dateStr.trim() === '—' || dateStr.trim() === '') return 0;
  const s = dateStr.trim();

  // 1. Try standard ISO or locale date parse
  const parsed = Date.parse(s);
  if (!isNaN(parsed)) return parsed;

  // 2. Try DD/MM/YYYY or DD-MM-YYYY (common in Indian and European receipts)
  const dmyMatch = s.match(/^(\d{1,2})[\/\-](\d{1,2})[\/\-](\d{4})$/);
  if (dmyMatch) {
    const day = parseInt(dmyMatch[1], 10);
    const month = parseInt(dmyMatch[2], 10) - 1;
    const year = parseInt(dmyMatch[3], 10);
    const dt = new Date(year, month, day);
    if (!isNaN(dt.getTime())) return dt.getTime();
  }

  // 3. Try YYYY/MM/DD or YYYY-MM-DD
  const ymdMatch = s.match(/^(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})$/);
  if (ymdMatch) {
    const year = parseInt(ymdMatch[1], 10);
    const month = parseInt(ymdMatch[2], 10) - 1;
    const day = parseInt(ymdMatch[3], 10);
    const dt = new Date(year, month, day);
    if (!isNaN(dt.getTime())) return dt.getTime();
  }

  return 0;
};
