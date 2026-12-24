import { $, api, colors, currency, currencyCompact, escapeHtml, state } from './state.js';

function accountColor(account, chartAccounts) {
  const idx = chartAccounts.indexOf(account);
  return colors[(idx >= 0 ? idx : 0) % colors.length];
}

export function renderChartLegend(chartAccounts) {
  const legend = $('#chartLegend');
  if (!legend) return;
  legend.innerHTML = chartAccounts
    .map(acc => `<span><i style="background:${accountColor(acc, chartAccounts)}"></i>${escapeHtml(acc)}</span>`)
    .join('');
}

export function drawChart(points, chartAccounts = []) {
  const canvas = $('#spendChart');
  const empty = $('#chartEmpty');
  const tooltip = $('#chartTooltip');
  const ctx = canvas.getContext('2d');
  const box = canvas.getBoundingClientRect();
  const dpr = devicePixelRatio || 1;
  canvas.width = box.width * dpr;
  canvas.height = box.height * dpr;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, box.width, box.height);
  state.chartSegments = [];
  if (tooltip) tooltip.hidden = true;

  renderChartLegend(chartAccounts);
  if (!points.length) {
    empty.style.display = 'grid';
    return;
  }
  empty.style.display = 'none';

  const padding = { l: 14, r: 14, t: 18, b: 28 };
  const w = box.width - padding.l - padding.r;
  const h = box.height - padding.t - padding.b;
  const max = Math.max(...points.map(p => p.value), 1);

  ctx.font = '10px Manrope';
  ctx.strokeStyle = '#eeedf3';
  ctx.lineWidth = 1;
  for (let i = 0; i < 4; i++) {
    const y = padding.t + (h * i) / 3;
    ctx.beginPath();
    ctx.moveTo(padding.l, y);
    ctx.lineTo(box.width - padding.r, y);
    ctx.stroke();
  }

  const slotW = w / points.length;
  const barW = Math.min(48, Math.max(10, slotW * 0.56));
  const multiYear = new Set(points.map(p => p.month.slice(0, 4))).size > 1;
  const baseline = padding.t + h;

  points.forEach((p, i) => {
    const x = padding.l + slotW * i + (slotW - barW) / 2;
    const d = new Date(`${p.month}-02`);
    const label = multiYear ? `${d.toLocaleString('en', { month: 'short' })} '${p.month.slice(2, 4)}` : d.toLocaleString('en', { month: 'short' });
    let currentY = baseline;

    (p.breakdown || []).forEach(seg => {
      if (seg.value <= 0) return;
      const segH = Math.max(6, (seg.value / max) * h * 0.88);
      const color = accountColor(seg.account, chartAccounts);
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.roundRect(x, currentY - segH, barW, segH, [3, 3, 0, 0]);
      ctx.fill();
      state.chartSegments.push({
        x,
        y: currentY - segH,
        w: barW,
        h: segH,
        slotX: padding.l + slotW * i,
        slotW,
        month: p.month,
        label,
        total: p.value,
        account: seg.account,
        value: seg.value,
        color,
        breakdown: p.breakdown,
      });
      currentY -= segH;
    });

    ctx.fillStyle = '#8e8c98';
    ctx.textAlign = 'center';
    ctx.fillText(label, x + barW / 2, box.height - 8);
  });
}

export function handleChartHover(e) {
  const canvas = $('#spendChart');
  const tooltip = $('#chartTooltip');
  if (!state.chartSegments.length || !tooltip) return;
  const rect = canvas.getBoundingClientRect();
  const mx = e.clientX - rect.left;
  const my = e.clientY - rect.top;

  const exact = state.chartSegments.find(s => mx >= s.x && mx <= s.x + s.w && my >= s.y && my <= s.y + s.h);
  const slot = exact || state.chartSegments.find(s => mx >= s.slotX && mx <= s.slotX + s.slotW);
  if (!slot) {
    tooltip.hidden = true;
    canvas.style.cursor = 'default';
    return;
  }
  canvas.style.cursor = 'pointer';
  const rowsHtml = slot.breakdown
    .map(
      b =>
        `<small><i style="background:${exact && exact.account === b.account ? '#fff' : slot.color}"></i>${escapeHtml(b.account)}: <b>${currencyCompact.format(b.value)}</b></small>`
    )
    .join('');
  tooltip.innerHTML = `
    <strong>${escapeHtml(slot.label)} · ${currencyCompact.format(slot.total)}</strong>
    ${exact ? `<div class="tooltip-focus">Clicked: ${escapeHtml(exact.account)} (${currencyCompact.format(exact.value)})</div>` : ''}
    ${rowsHtml}
    <div class="tooltip-hint">Click bar for full breakdown</div>
  `;
  tooltip.hidden = false;
  const left = Math.min(Math.max(8, mx - 80), rect.width - 190);
  const top = Math.max(4, my - 90);
  tooltip.style.left = `${left}px`;
  tooltip.style.top = `${top}px`;
}

export async function openBarBreakdown(e, onOpenTransactions) {
  const canvas = $('#spendChart');
  if (!state.chartSegments.length) return;
  const rect = canvas.getBoundingClientRect();
  const mx = e.clientX - rect.left;
  const my = e.clientY - rect.top;
  const exact = state.chartSegments.find(s => mx >= s.x && mx <= s.x + s.w && my >= s.y && my <= s.y + s.h);
  const slot = exact || state.chartSegments.find(s => mx >= s.slotX && mx <= s.slotX + s.slotW);
  if (!slot) return;

  const year = Number(slot.month.slice(0, 4));
  const month = Number(slot.month.slice(5, 7));
  const monthFrom = `${slot.month}-01`;
  const lastDay = new Date(year, month, 0).getDate();
  const monthTo = `${slot.month}-${String(lastDay).padStart(2, '0')}`;
  const targetAccount = exact ? exact.account : '';

  const params = new URLSearchParams({ from: monthFrom, to: monthTo });
  if (targetAccount) params.set('account', targetAccount);

  const [ov, tx] = await Promise.all([
    api(`/api/overview?${params.toString()}`),
    api(`/api/transactions?${params.toString()}`),
  ]);

  $('#breakdownTitle').textContent = targetAccount ? `${targetAccount} · ${slot.label}` : `All spending · ${slot.label}`;
  $('#breakdownTotal').textContent = `${currency.format(ov.total)} across ${ov.count} purchase${ov.count === 1 ? '' : 's'}${ov.refunds > 0 ? ` (${currency.format(ov.refunds)} refunded)` : ''}`;

  $('#breakdownCategories').innerHTML = ov.categories.length
    ? ov.categories
        .map(
          c =>
            `<div class="breakdown-cat"><span>${escapeHtml(c.category)}</span><b>${currency.format(c.value)}</b></div>`
        )
        .join('')
    : '<small class="empty-rules">No category spend in this selection.</small>';

  $('#breakdownTxns').innerHTML = tx.transactions.length
    ? tx.transactions
        .slice(0, 25)
        .map(
          t =>
            `<div class="breakdown-txn"><div><strong>${escapeHtml(t.description)}</strong><small>${t.date} · ${escapeHtml(t.category)}</small></div><b>${t.direction === 'credit' ? '+' : '−'}${currency.format(t.amount)}</b></div>`
        )
        .join('')
    : '<small class="empty-rules">No transactions found.</small>';

  $('#breakdownOpenLedger').onclick = () => {
    $('#breakdownDialog').close();
    onOpenTransactions({ from: monthFrom, to: monthTo, account: targetAccount });
  };
  $('#breakdownDialog').showModal();
}
