import { $, api, currency, escapeHtml, shortName, state } from './state.js';

let sortKey = 'date';
let sortDirection = 'descending';

function populateSelect(select, values, label) {
  const existing = select.value;
  select.innerHTML = `<option value="">${label}</option>` + values.map(v => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('');
  select.value = existing;
}

export function updateSelectionSummary() {
  const rows = window.currentRows || [];
  const netFiltered = rows.reduce((sum, r) => sum + (r.direction === 'credit' ? -r.amount : r.amount), 0);
  $('#filteredSummary').textContent = `${rows.length} transaction${rows.length === 1 ? '' : 's'} · Net ${currency.format(netFiltered)}`;

  const selectedRows = rows.filter(r => state.selectedIds.has(r.id));
  const selectedEl = $('#selectedSummary');
  const clearBtn = $('#clearSelection');
  if (selectedRows.length) {
    const debits = selectedRows.filter(r => r.direction === 'debit').reduce((s, r) => s + r.amount, 0);
    const credits = selectedRows.filter(r => r.direction === 'credit').reduce((s, r) => s + r.amount, 0);
    const net = debits - credits;
    selectedEl.textContent = `${selectedRows.length} selected · Total ${currency.format(net)}${credits > 0 ? ` (Debits ${currency.format(debits)}, Credits ${currency.format(credits)})` : ''}`;
    clearBtn.hidden = false;
  } else {
    selectedEl.textContent = 'Tick rows to calculate a custom total';
    clearBtn.hidden = true;
  }
  const selectAll = $('#selectAllTxns');
  if (selectAll) {
    selectAll.checked = rows.length > 0 && selectedRows.length === rows.length;
    selectAll.indeterminate = selectedRows.length > 0 && selectedRows.length < rows.length;
  }
}

export async function loadTransactions() {
  const fromVal = $('#txnFromDate')?.value || state.from;
  const toVal = $('#txnToDate')?.value || state.to;
  const settings = {
    from: fromVal,
    to: toVal,
    category: $('#categoryFilter').value,
    account: $('#accountFilter').value,
    type: $('#typeFilter').value,
    source: $('#sourceFilter').value,
    search: $('#searchTransactions').value.trim(),
    includeIgnored: $('#showIgnored').checked ? 'true' : 'false',
  };
  const data = await api(`/api/transactions?${new URLSearchParams(settings).toString()}`);
  state.facets = data.facets;
  populateSelect($('#categoryFilter'), data.facets.categories, 'All categories');
  populateSelect($('#accountFilter'), data.facets.accounts, 'All payment methods');
  populateSelect($('#typeFilter'), data.facets.types || [], 'All types');
  populateSelect($('#sourceFilter'), data.facets.sources || [], 'All sources');

  const tbody = $('#transactionTable');
  const rows = [...data.transactions].sort((a, b) => {
    let comparison;
    if (sortKey === 'amount') comparison = Number(a.amount) - Number(b.amount);
    else if (sortKey === 'date') comparison = a.date.localeCompare(b.date);
    else comparison = a.description.localeCompare(b.description, undefined, { numeric: true, sensitivity: 'base' });
    if (comparison !== 0) return sortDirection === 'ascending' ? comparison : -comparison;
    const dateComparison = b.date.localeCompare(a.date);
    return dateComparison || Number(b.id) - Number(a.id);
  });
  document.querySelectorAll('[data-sort]').forEach(button => {
    const active = button.dataset.sort === sortKey;
    const header = button.closest('th');
    const label = button.textContent.trim().replace(/[↑↓]$/, '').trim();
    header.setAttribute('aria-sort', active ? sortDirection : 'none');
    button.setAttribute('aria-label', `Sort by ${label.toLowerCase()} ${active ? (sortDirection === 'ascending' ? 'ascending' : 'descending') : 'ascending'}`);
    button.querySelector('span').textContent = active ? (sortDirection === 'ascending' ? '↑' : '↓') : '';
  });
  const visibleIds = new Set(rows.map(r => r.id));
  state.selectedIds = new Set([...state.selectedIds].filter(id => visibleIds.has(id)));
  tbody.innerHTML = rows
    .map(
      r =>
        `<tr class="${r.is_ignored || r.is_duplicate ? 'row-muted' : ''}"><td class="col-check"><input type="checkbox" class="row-check" data-check="${r.id}" ${state.selectedIds.has(r.id) ? 'checked' : ''}></td><td>${r.date.split('-').reverse().join('/')}</td><td class="description-cell"><strong>${escapeHtml(r.description)}</strong><small>${r.rule_reason ? escapeHtml(r.rule_reason) : escapeHtml(r.transaction_type.replace('_', ' '))}</small></td><td>${escapeHtml(shortName(r.account, 18))}</td><td><span class="pill ${r.category.split(' ')[0]}">${escapeHtml(r.category)}</span></td><td class="amount">${r.direction === 'credit' ? '+' : '−'}${currency.format(r.amount)}</td><td><button class="row-action" data-edit="${r.id}">Review</button></td></tr>`
    )
    .join('');
  $('#tableEmpty').style.display = rows.length ? 'none' : 'block';
  window.currentRows = rows;
  updateSelectionSummary();
}

export function toggleTransactionSort(key) {
  if (key === sortKey) {
    sortDirection = sortDirection === 'ascending' ? 'descending' : 'ascending';
  } else {
    sortKey = key;
    sortDirection = 'ascending';
  }
  loadTransactions();
}

export function openDrawer(id) {
  const r = (window.currentRows || []).find(x => x.id === Number(id));
  if (!r) return;
  state.currentTransaction = r;
  $('#drawerTitle').textContent = r.description;
  $('#drawerSubtitle').textContent = `${r.date} · ${r.account} · ${r.source}`;
  $('#drawerAmount').textContent = `${r.direction === 'credit' ? '+' : '−'}${currency.format(r.amount)}`;
  const categories = [
    ...new Set([
      'Food & dining',
      'Groceries',
      'Fuel',
      'Travel',
      'Shopping',
      'Bills & utilities',
      'Entertainment',
      'Health',
      'Education',
      'Rent & housing',
      'Investments',
      'Fees & taxes',
      'Cashback & rewards',
      'Transfers',
      'Other',
      ...state.facets.categories,
    ]),
  ];
  $('#editCategory').innerHTML = categories.map(c => `<option ${c === r.category ? 'selected' : ''}>${escapeHtml(c)}</option>`).join('');
  $('#editType').value = r.transaction_type;
  $('#editIgnored').checked = !!r.is_ignored;
  $('#editDuplicate').checked = !!r.is_duplicate;
  $('#editNote').value = r.note || '';
  $('#ruleReason').textContent = r.rule_reason ? `Auto rule: ${r.rule_reason}` : 'No automatic rule was applied.';
  $('#transactionDialog').showModal();
}

export function openAddTransactionDialog() {
  $('#addTxnDate').value = new Date().toISOString().slice(0, 10);
  $('#addTxnDesc').value = '';
  $('#addTxnAmount').value = '';
  $('#addTxnDirection').value = 'debit';
  $('#addTxnAccount').value = state.facets.accounts[0] || 'Manual entry';
  $('#addTxnCategory').value = 'Other';
  $('#addTxnType').value = 'expense';
  $('#addTxnIgnored').checked = false;
  $('#addTxnNote').value = '';
  $('#addTxnError').textContent = '';
  $('#addTransactionDialog').showModal();
}
