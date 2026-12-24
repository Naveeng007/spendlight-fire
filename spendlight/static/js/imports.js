import { $, api, escapeHtml, state, todayRange } from './state.js';

export function showResult(html, error = false) {
  $('#importResult').innerHTML = `<div class="result-message ${error ? 'error' : ''}">${html}</div>`;
}

export async function loadParsers() {
  try {
    const data = await api('/api/parsers');
    $('#parserList').innerHTML = data.parsers
      .map(
        p =>
          `<div class="parser-row"><span class="parser-logo ${p.kind === 'csv' ? 'upi' : p.badge === 'A' ? 'axis' : ''}">${escapeHtml(p.badge)}</span><div><strong>${escapeHtml(p.name)}</strong><small>${escapeHtml(p.description)}</small></div><span class="ready">${escapeHtml(p.status)}</span></div>`
      )
      .join('');
  } catch (e) {
    console.error(e);
  }
}

export async function loadRules() {
  try {
    const data = await api('/api/rules');
    const host = $('#customRulesList');
    if (!data.rules.length) {
      host.innerHTML = '<small class="empty-rules">No custom rules yet. Add a keyword above to auto-tag or ignore future &amp; existing matches.</small>';
    } else {
      host.innerHTML = data.rules
        .map(
          r =>
            `<div class="custom-rule-chip"><span><b>${escapeHtml(r.pattern)}</b> → ${escapeHtml(r.category)} (${escapeHtml(r.transaction_type)}${r.is_ignored ? ', excluded' : ''})</span><button type="button" data-delete-rule="${r.id}" title="Delete rule">×</button></div>`
        )
        .join('');
    }
    const builtinHost = $('#builtinRulesList');
    if (builtinHost && data.builtin) {
      const exclusions = data.builtin.excluded_types.map(
        e => `<div class="builtin-item excluded"><b>Excluded · ${escapeHtml(e.label)}</b><small>${escapeHtml(e.keywords)}</small></div>`
      );
      const cats = data.builtin.category_keywords.map(
        c => `<div class="builtin-item"><b>${escapeHtml(c.category)}</b><small>${escapeHtml(c.keywords)}</small></div>`
      );
      builtinHost.innerHTML = [...exclusions, ...cats].join('');
    }
  } catch (e) {
    console.error(e);
  }
}

export async function importFile(file, password = '', onDone = null) {
  if (!file) return;
  if (!/\.(pdf|csv|tsv)$/i.test(file.name)) {
    showResult('Choose a PDF, CSV or TSV statement.', true);
    return;
  }
  state.pendingFile = file;
  showResult(`Reading <b>${escapeHtml(file.name)}</b> locally…`);
  const base64 = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1]);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
  try {
    const result = await api('/api/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename: file.name, content: base64, password }),
    });
    if (result.error_code === 'needs_password' || result.error_code === 'bad_password') {
      $('#passwordRow').hidden = false;
      $('#pdfPassword').focus();
      showResult(escapeHtml(result.notices[0]), true);
      return;
    }
    $('#passwordRow').hidden = true;
    $('#pdfPassword').value = '';
    state.pendingFile = null;
    let message = `<b>${result.added} transaction${result.added === 1 ? '' : 's'} added.</b> ${result.already_imported ? `${result.already_imported} already existed and were skipped.` : ''}`;
    if (result.notices.length) message += `<small>${result.notices.map(escapeHtml).join('<br>')}</small>`;
    showResult(message, result.added === 0 && result.notices.length > 0);
    if (result.added) {
      state.from = state.from || todayRange('year').from;
      state.to = state.to || todayRange('year').to;
      if (onDone) setTimeout(onDone, 600);
    }
  } catch (e) {
    showResult(escapeHtml(e.message), true);
  }
}
