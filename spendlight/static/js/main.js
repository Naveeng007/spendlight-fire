import { $, api, state, todayRange } from './state.js';
import { handleChartHover, openBarBreakdown } from './chart.js';
import { loadDashboard } from './dashboard.js';
import { loadTransactions, openAddTransactionDialog, openDrawer, toggleTransactionSort, updateSelectionSummary } from './transactions.js';
import { initFirePlanner, loadFirePlan } from './fire.js';
import { importFile, loadParsers, loadRules } from './imports.js';

function setRange(range) {
  state.range = range;
  if (range !== 'custom') Object.assign(state, todayRange(range));
  $('#fromDate').value = state.from;
  $('#toDate').value = state.to;
  if ($('#txnFromDate')) $('#txnFromDate').value = state.from;
  if ($('#txnToDate')) $('#txnToDate').value = state.to;
  document.querySelectorAll('[data-range]').forEach(b => b.classList.toggle('selected', b.dataset.range === range));
  refresh();
}

function showPage(page) {
  state.page = page;
  $('#sidebar').classList.remove('open');
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('active-page', p.id === page));
  document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.page === page));
  $('#pageTitle').textContent = page === 'dashboard' ? 'Your dashboard' : page === 'transactions' ? 'Your money, organised' : page === 'fire' ? 'Your FIRE plan' : 'Import centre';
  if (page === 'transactions') {
    if ($('#txnFromDate') && !$('#txnFromDate').value) $('#txnFromDate').value = state.from;
    if ($('#txnToDate') && !$('#txnToDate').value) $('#txnToDate').value = state.to;
    loadTransactions();
  }
  if (page === 'dashboard') loadDashboard();
  if (page === 'fire') loadFirePlan().catch(error => console.error(error));
  if (page === 'imports') {
    loadParsers();
    loadRules();
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

async function refresh() {
  try {
    if (state.page === 'dashboard') await loadDashboard();
    if (state.page === 'transactions') await loadTransactions();
  } catch (e) {
    console.error(e);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  Object.assign(state, todayRange('year'));
  $('#fromDate').value = state.from;
  $('#toDate').value = state.to;
  $('#txnFromDate').value = state.from;
  $('#txnToDate').value = state.to;
  loadDashboard();
  loadParsers();
  initFirePlanner();

  $('#spendChart').addEventListener('mousemove', handleChartHover);
  $('#spendChart').addEventListener('mouseleave', () => { $('#chartTooltip').hidden = true; });
  $('#spendChart').addEventListener('click', e => {
    openBarBreakdown(e, ({ from, to, account }) => {
      $('#txnFromDate').value = from;
      $('#txnToDate').value = to;
      showPage('transactions');
      setTimeout(() => {
        if (account) $('#accountFilter').value = account;
        loadTransactions();
      }, 150);
    });
  });

  $('#mobileMenu').addEventListener('click', () => $('#sidebar').classList.toggle('open'));
  document.querySelectorAll('[data-page]').forEach(b => b.addEventListener('click', () => showPage(b.dataset.page)));
  document.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => showPage(b.dataset.go)));
  document.querySelectorAll('[data-range]').forEach(b => b.addEventListener('click', () => setRange(b.dataset.range)));

  $('#applyDates').addEventListener('click', () => {
    state.from = $('#fromDate').value;
    state.to = $('#toDate').value;
    $('#txnFromDate').value = state.from;
    $('#txnToDate').value = state.to;
    state.range = 'custom';
    document.querySelectorAll('[data-range]').forEach(b => b.classList.toggle('selected', b.dataset.range === 'custom'));
    refresh();
  });

  $('#searchTransactions').addEventListener('input', () => {
    clearTimeout(window.searchTimer);
    window.searchTimer = setTimeout(loadTransactions, 220);
  });
  ['txnFromDate', 'txnToDate', 'categoryFilter', 'accountFilter', 'typeFilter', 'sourceFilter', 'showIgnored'].forEach(id =>
    $('#' + id).addEventListener('change', loadTransactions)
  );

  $('#selectAllTxns').addEventListener('change', e => {
    const rows = window.currentRows || [];
    if (e.target.checked) rows.forEach(r => state.selectedIds.add(r.id));
    else state.selectedIds.clear();
    document.querySelectorAll('.row-check').forEach(cb => { cb.checked = e.target.checked; });
    updateSelectionSummary();
  });

  $('#clearSelection').addEventListener('click', () => {
    state.selectedIds.clear();
    document.querySelectorAll('.row-check').forEach(cb => { cb.checked = false; });
    updateSelectionSummary();
  });

  $('#transactionTable').addEventListener('click', e => {
    if (e.target.dataset.edit) openDrawer(e.target.dataset.edit);
    if (e.target.dataset.check) {
      const id = Number(e.target.dataset.check);
      if (e.target.checked) state.selectedIds.add(id);
      else state.selectedIds.delete(id);
      updateSelectionSummary();
    }
  });
  document.querySelector('thead').addEventListener('click', e => {
    const button = e.target.closest('[data-sort]');
    if (button) toggleTransactionSort(button.dataset.sort);
  });

  $('#openAddTransaction').addEventListener('click', openAddTransactionDialog);
  $('#addTransactionForm').addEventListener('submit', async e => {
    e.preventDefault();
    $('#addTxnError').textContent = '';
    try {
      await api('/api/transactions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          date: $('#addTxnDate').value,
          description: $('#addTxnDesc').value.trim(),
          amount: Number($('#addTxnAmount').value),
          direction: $('#addTxnDirection').value,
          account: $('#addTxnAccount').value.trim() || 'Manual entry',
          category: $('#addTxnCategory').value,
          transaction_type: $('#addTxnType').value,
          is_ignored: $('#addTxnIgnored').checked,
          note: $('#addTxnNote').value.trim(),
        }),
      });
      $('#addTransactionDialog').close();
      refresh();
    } catch (err) {
      $('#addTxnError').textContent = err.message;
    }
  });

  $('#chooseFile').addEventListener('click', () => $('#filePicker').click());
  $('#filePicker').addEventListener('change', e => importFile(e.target.files[0], '', () => showPage('dashboard')));
  $('#retryWithPassword').addEventListener('click', () => {
    if (state.pendingFile) importFile(state.pendingFile, $('#pdfPassword').value, () => showPage('dashboard'));
  });

  const zone = $('#dropZone');
  ['dragenter', 'dragover'].forEach(event => zone.addEventListener(event, e => { e.preventDefault(); zone.classList.add('dragging'); }));
  ['dragleave', 'drop'].forEach(event => zone.addEventListener(event, e => { e.preventDefault(); zone.classList.remove('dragging'); }));
  zone.addEventListener('drop', e => importFile(e.dataTransfer.files[0], '', () => showPage('dashboard')));

  $('#ruleForm').addEventListener('submit', async e => {
    e.preventDefault();
    const pattern = $('#rulePattern').value.trim();
    if (!pattern) return;
    await api('/api/rules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        pattern,
        category: $('#ruleCategory').value,
        transaction_type: $('#ruleType').value,
        is_ignored: $('#ruleIgnored').checked,
      }),
    });
    $('#rulePattern').value = '';
    $('#ruleIgnored').checked = false;
    loadRules();
  });

  $('#customRulesList').addEventListener('click', async e => {
    const id = e.target.dataset.deleteRule;
    if (!id) return;
    await api(`/api/rules/${id}`, { method: 'DELETE' });
    loadRules();
  });

  $('#saveEdit').addEventListener('click', async e => {
    e.preventDefault();
    const r = state.currentTransaction;
    await api(`/api/transactions/${r.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        category: $('#editCategory').value,
        transaction_type: $('#editType').value,
        is_ignored: $('#editIgnored').checked,
        is_duplicate: $('#editDuplicate').checked,
        note: $('#editNote').value,
      }),
    });
    $('#transactionDialog').close();
    loadTransactions();
  });

  $('#deleteTxn').addEventListener('click', async () => {
    const r = state.currentTransaction;
    if (!r) return;
    await api(`/api/transactions/${r.id}`, { method: 'DELETE' });
    $('#transactionDialog').close();
    loadTransactions();
  });

  window.addEventListener('resize', () => state.page === 'dashboard' && loadDashboard());
});
