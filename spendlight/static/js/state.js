export const state = {
  page: 'dashboard',
  range: 'year',
  from: '',
  to: '',
  currentTransaction: null,
  pendingFile: null,
  chartSegments: [],
  selectedIds: new Set(),
  facets: { categories: [], accounts: [], sources: [], types: [] },
};

export const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 });
export const currencyCompact = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
export const colors = ['#7057eb', '#15aa7c', '#e5a43d', '#4d9ed6', '#ed7c91', '#9b59b6', '#e67e22', '#2ecc71'];

export const $ = selector => document.querySelector(selector);

export function inputDate(value) {
  const offset = value.getTimezoneOffset() * 60000;
  return new Date(value.getTime() - offset).toISOString().slice(0, 10);
}

export function todayRange(range) {
  const now = new Date();
  let from;
  if (range === 'month') from = new Date(now.getFullYear(), now.getMonth(), 1);
  else if (range === 'all') from = new Date(2000, 0, 1);
  else from = new Date(now.getFullYear(), 0, 1);
  return { from: inputDate(from), to: inputDate(now) };
}

export async function api(path, options = {}) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || 'Something went wrong');
  return body;
}

export function query(extra = {}) {
  return new URLSearchParams({ from: state.from, to: state.to, ...extra }).toString();
}

export function shortName(name, length = 24) {
  return name.length > length ? `${name.slice(0, length - 1)}…` : name;
}

export function initials(text) {
  return (text.match(/[A-Z0-9]/gi) || ['•']).slice(0, 2).join('').toUpperCase();
}

export function escapeHtml(input = '') {
  return String(input).replace(/[&<>'"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;' }[c]));
}
