import { $, api, colors, currency, escapeHtml, initials, query, shortName } from './state.js';
import { drawChart } from './chart.js';

function renderCategories(categories, total) {
  const host = $('#categoryList');
  if (!categories.length) {
    host.innerHTML = '<div class="empty-state small">Nothing to break down yet.</div>';
    return;
  }
  host.innerHTML = categories
    .slice(0, 6)
    .map(
      (r, i) =>
        `<div class="category-row"><div class="category-meta"><b>${escapeHtml(r.category)}</b><span>${currency.format(r.value)}</span></div><div class="progress"><i style="width:${Math.max(4, (r.value / Math.max(total, 1)) * 100)}%;background:${colors[i % colors.length]}"></i></div></div>`
    )
    .join('');
}

function renderAccounts(accounts) {
  const host = $('#accountList');
  host.innerHTML = accounts.length
    ? accounts
        .slice(0, 4)
        .map(
          (r, i) =>
            `<div class="account-row"><span class="account-dot" style="background:${colors[i % colors.length]}20;color:${colors[i % colors.length]}">${initials(r.account)}</span><div><strong>${escapeHtml(shortName(r.account, 20))}</strong><small>Imported payment method</small></div><b>${currency.format(r.value)}</b></div>`
        )
        .join('')
    : '<div class="empty-state small">Import a card or UPI export.</div>';
}

function renderRecent(rows) {
  const host = $('#recentList');
  host.innerHTML = rows.length
    ? rows
        .slice(0, 4)
        .map(
          r =>
            `<div class="recent-row"><span class="merchant-icon">${initials(r.description)}</span><div><strong>${escapeHtml(shortName(r.description, 24))}</strong><small>${escapeHtml(r.category)} · ${r.date}</small></div><b>${r.direction === 'credit' ? '+' : ''}${currency.format(r.amount)}</b></div>`
        )
        .join('')
    : '<div class="empty-state small">Your latest activity will live here.</div>';
}

export async function loadDashboard() {
  const data = await api(`/api/overview?${query()}`);
  $('#totalSpend').textContent = currency.format(data.total);
  $('#metricCount').textContent = data.count;
  $('#cashbackText').textContent = data.cashback > 0 ? `${currency.format(data.cashback)} cashback earned` : 'cleansed & analysed';
  const refundNote = data.refunds > 0 ? ` · ${currency.format(data.refunds)} refunded` : '';
  $('#transactionCount').textContent = data.count ? `${data.count} purchases${refundNote}` : 'No purchases yet';
  const top = data.categories[0];
  $('#topCategory').textContent = top ? top.category : '—';
  $('#topCategoryAmount').textContent = top ? currency.format(top.value) : 'No data yet';
  const health = data.health;
  const issues = (health.ignored || 0) + (health.duplicates || 0);
  $('#qualityMetric').textContent = health.total ? `${Math.max(0, 100 - Math.round((issues / health.total) * 100))}%` : '100%';
  $('#qualityText').textContent = issues ? `${issues} transfer / duplicate flags` : 'ready for imports';
  $('#insightText').textContent = top && data.total > 0
    ? `${top.category} makes up ${Math.round((top.value / data.total) * 100)}% of your net spending in this period.`
    : 'Import a statement to uncover your spending story.';
  renderCategories(data.categories, data.total);
  renderAccounts(data.accounts);
  drawChart(data.months, data.chart_accounts || []);
  const tx = await api(`/api/transactions?${query()}`);
  renderRecent(tx.transactions);
}
