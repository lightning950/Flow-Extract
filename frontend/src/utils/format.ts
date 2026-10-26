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

export const formatDate = (dateStr?: string | null): string => {
  if (!dateStr) return '—';
  return dateStr;
};
