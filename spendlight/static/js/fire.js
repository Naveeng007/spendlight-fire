import { $, api, escapeHtml } from './state.js';

const money = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  maximumFractionDigits: 0,
});
const monthNames = Array.from({ length: 12 }, (_, index) =>
  new Intl.DateTimeFormat('en', { month: 'long' }).format(new Date(2026, index, 1))
);
const MAX_HORIZON = 30;
const MAX_RUNWAY_YEARS = 100;
const MAX_CATEGORY_EXPENSES = 1_000_000_000;
const EXPENSE_ESTIMATOR_STORAGE_KEY = 'spendlight.fire-expense-estimator.v1';
const EXPENSE_CATEGORY_PRESETS = [
  { name: 'Rent & Maintenance', hint: 'Rent, society maintenance, repairs' },
  { name: '2 Children (School & Needs)', hint: 'CBSE/ICSE fees, books, uniforms, tuition, activities' },
  { name: 'Groceries, Utilities & Help', hint: 'Groceries, utilities, internet, household help' },
  { name: 'Healthcare & Insurance', hint: 'Insurance premiums, medicines, routine care' },
  { name: 'Transport', hint: 'Fuel, public transport, vehicle maintenance' },
  { name: 'Travel & Misc', hint: 'Domestic/international trips, gifts, miscellaneous' },
  { name: 'Enjoyment', hint: 'Dining out, hobbies, entertainment' },
];

function currentMonthKey() {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
}

function currentMonthNumber() {
  const now = new Date();
  return now.getFullYear() * 12 + now.getMonth();
}

function monthKey(year, month) {
  return `${year}-${String(month).padStart(2, '0')}`;
}

function projectionDate(monthIndex) {
  const total = currentMonthNumber() + monthIndex;
  return { year: Math.floor(total / 12), month: total % 12 + 1 };
}

function defaultExpenseCategories() {
  return EXPENSE_CATEGORY_PRESETS.map(category => ({
    ...category,
    monthly_amount: null,
    inflation_rate: null,
    notes: category.hint,
    is_custom: false,
  }));
}

function loadExpenseEstimatorCache() {
  try {
    const serialized = localStorage.getItem(EXPENSE_ESTIMATOR_STORAGE_KEY);
    expenseEstimatorCacheReadError = '';
    if (!serialized) return null;
    const cached = JSON.parse(serialized);
    const isValidCategory = category => category
      && typeof category.name === 'string'
      && typeof category.notes === 'string'
      && typeof category.is_custom === 'boolean'
      && (category.monthly_amount === null
        || (Number.isFinite(category.monthly_amount) && category.monthly_amount >= 0))
      && (category.inflation_rate === null
        || (Number.isFinite(category.inflation_rate) && category.inflation_rate >= 0 && category.inflation_rate <= 30));
    if (
      !Array.isArray(cached.expense_categories)
      || cached.expense_categories.length === 0
      || cached.expense_categories.length > 50
      || !cached.expense_categories.every(isValidCategory)
      || !Number.isFinite(cached.expense_category_default_inflation)
      || cached.expense_category_default_inflation < 0
      || cached.expense_category_default_inflation > 30
    ) {
      throw new Error('Saved category details have an unexpected format.');
    }
    return cached;
  } catch (error) {
    expenseEstimatorCacheReadError = `Could not load saved category details: ${error.message}`;
    return null;
  }
}

function saveExpenseEstimatorCache(settings) {
  try {
    localStorage.setItem(EXPENSE_ESTIMATOR_STORAGE_KEY, JSON.stringify({
      expense_categories: settings.expense_categories,
      expense_category_default_inflation: settings.expense_category_default_inflation,
    }));
    return null;
  } catch (error) {
    return `Category details could not be cached in this browser: ${error.message}`;
  }
}

const defaults = {
  monthly_salary: 0,
  tax_rate: 20,
  quarterly_rsu: 0,
  annual_bonus: 0,
  bonus_month: 3,
  current_corpus: 0,
  monthly_expenses: 0,
  inflation_rate: 6,
  swr: 4,
  return_rate: 8,
  salary_investment_rate: 0,
  target_years: 5,
  horizon_years: 5,
  annual_expense_percentages: {},
  salary_changes: [],
  planned_expenses: [],
  expense_categories: [],
  salary_as_of: currentMonthKey(),
};

const inputIds = {
  monthly_salary: 'fireSalary',
  tax_rate: 'fireTaxRate',
  quarterly_rsu: 'fireRsu',
  annual_bonus: 'fireBonus',
  bonus_month: 'fireBonusMonth',
  current_corpus: 'fireCorpus',
  monthly_expenses: 'fireExpenses',
  inflation_rate: 'fireInflation',
  swr: 'fireSwr',
  return_rate: 'fireReturn',
  salary_investment_rate: 'fireSavingsRate',
  target_years: 'fireTargetYears',
  horizon_years: 'fireHorizonYears',
};

let initialized = false;
let monthlyData = null;
let monthlyRequest = 0;
let salaryChanges = [];
let plannedExpenses = [];
let expenseCategories = defaultExpenseCategories();
let annualExpensePercentages = {};
let salaryAsOf = currentMonthKey();
let expenseEstimatorCacheReadError = '';

function applySalaryChange(compensation, change) {
  compensation.monthly_salary = change.monthly_salary;
  if (change.quarterly_rsu !== undefined) compensation.quarterly_rsu = change.quarterly_rsu;
  if (change.annual_bonus !== undefined) compensation.annual_bonus = change.annual_bonus;
}

function applyLegacyRaise(compensation, raiseRate) {
  compensation.monthly_salary = Math.round(compensation.monthly_salary * (1 + raiseRate / 100));
}

function buildCompensationSchedule(settings, months) {
  const changes = new Map(settings.salary_changes.map(change => [
    monthKey(change.year, change.month),
    change,
  ]));
  const schedule = [];
  const compensation = {
    monthly_salary: settings.monthly_salary,
    quarterly_rsu: settings.quarterly_rsu,
    annual_bonus: settings.annual_bonus,
  };
  for (let month = 1; month <= months; month += 1) {
    const at = projectionDate(month);
    const changeKey = monthKey(at.year, at.month);
    if (changes.has(changeKey)) applySalaryChange(compensation, changes.get(changeKey));
    schedule.push({ ...compensation });
  }
  return schedule;
}

function advanceCompensationToCurrentMonth(settings, legacyRaiseRate, legacyRaiseMonth) {
  const asOf = /^\d{4}-(0[1-9]|1[0-2])$/.test(settings.salary_as_of || '')
    ? settings.salary_as_of
    : currentMonthKey();
  const current = currentMonthKey();
  let [year, month] = asOf.split('-').map(Number);
  const [currentYear, currentMonth] = current.split('-').map(Number);
  const compensation = {
    monthly_salary: settings.monthly_salary,
    quarterly_rsu: settings.quarterly_rsu,
    annual_bonus: settings.annual_bonus,
  };
  const changes = new Map(
    settings.salary_changes.map(change => [monthKey(change.year, change.month), change])
  );

  for (let count = 0; count < 600 && (year < currentYear || (year === currentYear && month < currentMonth)); count += 1) {
    month += 1;
    if (month > 12) {
      year += 1;
      month = 1;
    }
    const changeKey = monthKey(year, month);
    if (changes.has(changeKey)) applySalaryChange(compensation, changes.get(changeKey));
    else if (legacyRaiseMonth === month) applyLegacyRaise(compensation, legacyRaiseRate);
  }

  settings.monthly_salary = compensation.monthly_salary;
  settings.quarterly_rsu = compensation.quarterly_rsu;
  settings.annual_bonus = compensation.annual_bonus;
  settings.salary_as_of = current;
}

function materializeLegacyRaises(settings, legacyRaiseRate, legacyRaiseMonth) {
  if (
    legacyRaiseRate <= 0
    || !Number.isInteger(legacyRaiseMonth)
    || legacyRaiseMonth < 1
    || legacyRaiseMonth > 12
  ) return;

  const changes = new Map(settings.salary_changes.map(change => [
    monthKey(change.year, change.month),
    change,
  ]));
  const compensation = {
    monthly_salary: settings.monthly_salary,
    quarterly_rsu: settings.quarterly_rsu,
    annual_bonus: settings.annual_bonus,
  };
  for (let month = 1; month <= MAX_HORIZON * 12; month += 1) {
    const at = projectionDate(month);
    const key = monthKey(at.year, at.month);
    if (changes.has(key)) {
      applySalaryChange(compensation, changes.get(key));
    } else if (at.month === legacyRaiseMonth) {
      applyLegacyRaise(compensation, legacyRaiseRate);
      if (changes.size >= 100) break;
      changes.set(key, {
        year: at.year,
        month: at.month,
        monthly_salary: compensation.monthly_salary,
      });
    }
  }
  settings.salary_changes = Array.from(changes.values())
    .sort((a, b) => a.year - b.year || a.month - b.month);
}

function normalizeSettings(settings) {
  const normalized = {
    ...defaults,
    ...settings,
    salary_changes: Array.isArray(settings.salary_changes) ? settings.salary_changes : [],
    planned_expenses: Array.isArray(settings.planned_expenses) ? settings.planned_expenses : [],
    expense_categories: Array.isArray(settings.expense_categories) ? settings.expense_categories : [],
    annual_expense_percentages: settings.annual_expense_percentages || {},
  };
  const legacyRaiseRate = Number(normalized.annual_raise_rate) || 0;
  const legacyRaiseMonth = normalized.raise_month === null || normalized.raise_month === ''
    ? null
    : Number(normalized.raise_month);
  normalized.horizon_years = Math.min(MAX_HORIZON, Math.max(1, Number(normalized.horizon_years) || 5));
  normalized.target_years = Math.min(
    normalized.horizon_years,
    Math.max(1, Number(normalized.target_years) || 5)
  );
  for (let year = 1; year <= normalized.horizon_years; year += 1) {
    normalized.annual_expense_percentages[String(year)] ??= 100;
  }
  advanceCompensationToCurrentMonth(normalized, legacyRaiseRate, legacyRaiseMonth);
  materializeLegacyRaises(normalized, legacyRaiseRate, legacyRaiseMonth);
  delete normalized.annual_raise_rate;
  delete normalized.raise_month;
  return normalized;
}

function setTargetOptions(horizon, preferredYear) {
  const select = $('#fireTargetYears');
  const selected = Math.min(Number(preferredYear) || 5, horizon);
  select.innerHTML = Array.from({ length: horizon }, (_, index) => {
    const year = index + 1;
    return `<option value="${year}">${year} year${year === 1 ? '' : 's'}</option>`;
  }).join('');
  select.value = String(selected);
}

function setHorizonOptions(preferredYear) {
  const select = $('#fireHorizonYears');
  select.innerHTML = Array.from({ length: MAX_HORIZON }, (_, index) => {
    const year = index + 1;
    return `<option value="${year}">${year} year${year === 1 ? '' : 's'}</option>`;
  }).join('');
  select.value = String(preferredYear);
}

function renderExpenseCategoryEditor() {
  $('#fireExpenseCategories').innerHTML = expenseCategories.map((category, index) => `
    <div class="fire-expense-category" data-category-index="${index}" data-custom="${category.is_custom ? 'true' : 'false'}">
      <div class="fire-expense-category-title">
        <label>Category<input type="text" class="fire-expense-category-name" maxlength="80" value="${escapeHtml(category.name)}" ${category.is_custom ? 'required' : 'readonly'}></label>
        ${category.is_custom ? `<button type="button" class="row-action" data-remove-category="${index}">Remove</button>` : ''}
      </div>
      <div class="fire-expense-category-fields">
        <label>Monthly amount<input type="number" class="fire-category-amount" min="0" max="${MAX_CATEGORY_EXPENSES}" step="1" value="${category.monthly_amount ?? ''}" placeholder="Optional"></label>
        <label>Annual inflation %<input type="number" class="fire-category-inflation" min="0" max="30" step="0.1" value="${category.inflation_rate ?? ''}" placeholder="Default"></label>
        <label>Notes<input type="text" class="fire-category-notes" maxlength="200" value="${escapeHtml(category.notes)}" placeholder="${escapeHtml(category.hint || 'Optional breakdown')}"></label>
      </div>
    </div>`).join('');
}

function readExpenseCategoryRows() {
  expenseCategories = Array.from(document.querySelectorAll('#fireExpenseCategories .fire-expense-category')).map(row => {
    const amount = row.querySelector('.fire-category-amount').value;
    const inflation = row.querySelector('.fire-category-inflation').value;
    return {
      name: row.querySelector('.fire-expense-category-name').value.trim(),
      monthly_amount: amount === '' ? null : Number(amount),
      inflation_rate: inflation === '' ? null : Number(inflation),
      notes: row.querySelector('.fire-category-notes').value.trim(),
      is_custom: row.dataset.custom === 'true',
    };
  });
  return expenseCategories;
}

function calculateExpenseEstimate(categories, defaultInflation) {
  const entries = categories.filter(category => category.monthly_amount !== null);
  const total = entries.reduce((sum, category) => sum + category.monthly_amount, 0);
  const weightedInflation = entries.reduce((sum, category) => {
    return sum + category.monthly_amount * (category.inflation_rate ?? defaultInflation);
  }, 0);
  const inflationRate = total > 0
    ? Math.round(weightedInflation / total * 100) / 100
    : defaultInflation;
  return { hasAmounts: entries.length > 0, total, inflationRate };
}

function refreshExpenseEstimate() {
  const categories = readExpenseCategoryRows();
  const defaultInflation = Number($('#fireCategoryDefaultInflation').value);
  const estimate = calculateExpenseEstimate(categories, defaultInflation);
  $('#fireExpenseEstimateTotal').textContent = estimate.hasAmounts ? money.format(estimate.total) : '—';
  $('#fireExpenseEstimateInflation').textContent = estimate.hasAmounts
    ? `${estimate.inflationRate.toFixed(2)}%`
    : '—';
  $('#applyFireExpenseEstimate').disabled = !estimate.hasAmounts || estimate.total > MAX_CATEGORY_EXPENSES;
  $('#fireExpenseEstimateStatus').textContent = estimate.total > MAX_CATEGORY_EXPENSES
    ? 'The category total exceeds the supported monthly expense limit.'
    : estimate.hasAmounts
      ? 'Inflation is weighted by each category’s share of the monthly total; blank category rates use the fallback above.'
      : 'Enter a monthly amount in at least one category to build an estimate.';
  return estimate;
}

async function applyExpenseEstimate() {
  const estimate = refreshExpenseEstimate();
  if (!estimate.hasAmounts || estimate.total > MAX_CATEGORY_EXPENSES) return;
  $('#fireExpenses').value = String(estimate.total);
  $('#fireInflation').value = String(estimate.inflationRate);
  renderProjection();
  $('#fireExpenseEstimateStatus').textContent = 'Applying estimate and saving the FIRE plan…';
  const saved = await saveFirePlan();
  $('#fireExpenseEstimateStatus').textContent = saved
    ? 'Estimate and category details saved to this device.'
    : 'Estimate applied, but the plan was not saved. Check the save status above.';
}

function renderEventEditors() {
  const salaryHost = $('#fireSalaryChanges');
  salaryHost.innerHTML = salaryChanges.length
    ? salaryChanges.map((event, index) => `
        <div class="fire-event-row fire-salary-event" data-salary-index="${index}">
          <label>Effective month<input type="month" class="salary-change-date" value="${monthKey(event.year, event.month)}" required></label>
          <label>Gross salary / month<input type="number" class="salary-change-value" min="0" max="1000000000" step="1" value="${event.monthly_salary}" required></label>
          <label>Quarterly RSU / vest<input type="number" class="salary-change-rsu" min="0" max="1000000000" step="1" value="${event.quarterly_rsu ?? ''}" placeholder="Unchanged"></label>
          <label>Annual bonus<input type="number" class="salary-change-bonus" min="0" max="1000000000" step="1" value="${event.annual_bonus ?? ''}" placeholder="Unchanged"></label>
          <button type="button" class="row-action" data-remove-salary="${index}">Remove</button>
        </div>`).join('')
    : '<p class="fire-empty-events">No future salary changes scheduled.</p>';

  const expenseHost = $('#firePlannedExpenses');
  expenseHost.innerHTML = plannedExpenses.length
    ? plannedExpenses.map((event, index) => `
        <div class="fire-event-row fire-expense-event" data-expense-index="${index}">
          <label>Event<input type="text" class="planned-expense-name" maxlength="100" value="${escapeHtml(event.name)}" placeholder="Home, car, wedding" required></label>
          <label>Year<input type="number" class="planned-expense-year" min="1900" max="9998" step="1" value="${event.year}" required></label>
          <label>Month<select class="planned-expense-month">${monthNames.map((name, month) => `<option value="${month + 1}" ${event.month === month + 1 ? 'selected' : ''}>${name}</option>`).join('')}</select></label>
          <label>One-time amount<input type="number" class="planned-expense-amount" min="1" max="1000000000000" step="1" value="${event.amount}" required></label>
          <button type="button" class="row-action" data-remove-expense="${index}">Remove</button>
        </div>`).join('')
    : '<p class="fire-empty-events">No one-time expenses scheduled.</p>';
}

function readEventRows() {
  salaryChanges = Array.from(document.querySelectorAll('#fireSalaryChanges .fire-event-row')).map(row => {
    const [year, month] = row.querySelector('.salary-change-date').value.split('-').map(Number);
    const rsu = row.querySelector('.salary-change-rsu').value;
    const bonus = row.querySelector('.salary-change-bonus').value;
    return {
      year,
      month,
      monthly_salary: Number(row.querySelector('.salary-change-value').value),
      ...(rsu !== '' ? { quarterly_rsu: Number(rsu) } : {}),
      ...(bonus !== '' ? { annual_bonus: Number(bonus) } : {}),
    };
  }).sort((a, b) => a.year - b.year || a.month - b.month);
  plannedExpenses = Array.from(document.querySelectorAll('#firePlannedExpenses .fire-event-row')).map(row => ({
    name: row.querySelector('.planned-expense-name').value.trim(),
    year: Number(row.querySelector('.planned-expense-year').value),
    month: Number(row.querySelector('.planned-expense-month').value),
    amount: Number(row.querySelector('.planned-expense-amount').value),
  }));
}

function readSettings() {
  readEventRows();
  readExpenseCategoryRows();
  const settings = Object.fromEntries(Object.entries(inputIds).map(([key, id]) => {
    const value = $('#' + id).value;
    return [key, Number(value)];
  }));
  const percentages = Object.fromEntries(
    Object.entries(annualExpensePercentages)
      .filter(([year]) => Number(year) <= settings.horizon_years)
  );
  document.querySelectorAll('.fire-expense-percent').forEach(input => {
    percentages[input.dataset.year] = Number(input.value);
  });
  return {
    ...settings,
    salary_as_of: salaryAsOf || currentMonthKey(),
    salary_changes: salaryChanges,
    planned_expenses: plannedExpenses,
    expense_categories: expenseCategories,
    expense_category_default_inflation: Number($('#fireCategoryDefaultInflation').value),
    annual_expense_percentages: percentages,
  };
}

function applySettings(rawSettings) {
  const serverHasCategories = Array.isArray(rawSettings.expense_categories)
    && rawSettings.expense_categories.length > 0;
  const cachedEstimator = serverHasCategories ? null : loadExpenseEstimatorCache();
  const settings = normalizeSettings({
    ...rawSettings,
    expense_categories: serverHasCategories
      ? rawSettings.expense_categories
      : cachedEstimator?.expense_categories ?? rawSettings.expense_categories,
    expense_category_default_inflation: Number.isFinite(rawSettings.expense_category_default_inflation)
      ? rawSettings.expense_category_default_inflation
      : cachedEstimator?.expense_category_default_inflation ?? rawSettings.inflation_rate,
  });
  salaryChanges = settings.salary_changes.map(event => ({ ...event }));
  plannedExpenses = settings.planned_expenses.map(event => ({ ...event }));
  expenseCategories = settings.expense_categories.length
    ? settings.expense_categories.map(category => ({ ...category }))
    : defaultExpenseCategories();
  const presetNotes = new Map(EXPENSE_CATEGORY_PRESETS.map(category => [category.name, category.hint]));
  expenseCategories = expenseCategories.map(category => ({
    ...category,
    notes: category.notes || (!category.is_custom ? presetNotes.get(category.name) : '') || '',
  }));
  annualExpensePercentages = { ...settings.annual_expense_percentages };
  salaryAsOf = settings.salary_as_of;

  setHorizonOptions(settings.horizon_years);
  Object.entries(inputIds).forEach(([key, id]) => {
    $('#' + id).value = settings[key] ?? '';
  });
  $('#fireCategoryDefaultInflation').value = String(
    Number.isFinite(settings.expense_category_default_inflation)
      ? settings.expense_category_default_inflation
      : settings.inflation_rate
  );
  setTargetOptions(settings.horizon_years, settings.target_years);
  renderEventEditors();
  renderExpenseCategoryEditor();
}

function expensePercentage(settings, year) {
  return Number(settings.annual_expense_percentages[String(year)] ?? 100);
}

function plannedExpenseEventsByMonth(settings) {
  const expenses = new Map();
  settings.planned_expenses.forEach(event => {
    const key = monthKey(event.year, event.month);
    expenses.set(key, (expenses.get(key) || 0) + event.amount);
  });
  return expenses;
}

export function simulateFirePlan(settings, salaryInvestmentRate = settings.salary_investment_rate, monthlyCut = 0) {
  const months = settings.horizon_years * 12;
  const taxMultiplier = 1 - settings.tax_rate / 100;
  const monthlyTakeHome = settings.monthly_salary * taxMultiplier;
  const quarterlyRsuNet = settings.quarterly_rsu * taxMultiplier;
  const annualBonusNet = settings.annual_bonus * taxMultiplier;
  const monthlyReturn = (1 + settings.return_rate / 100) ** (1 / 12) - 1;
  const expenseGrowth = 1 + settings.inflation_rate / 100;
  const compensationSchedule = buildCompensationSchedule(settings, months);
  const expenseEvents = plannedExpenseEventsByMonth(settings);
  const yearlyEvents = new Map();
  const rows = [];
  let balance = settings.current_corpus;
  let unfundedExpenses = 0;
  let annualUnallocatedSalarySurplus = 0;
  let previousYearBalance = balance;

  for (let month = 1; month <= months; month += 1) {
    const years = Math.ceil(month / 12);
    const at = projectionDate(month);
    const compensation = compensationSchedule[month - 1];
    const salaryGross = compensation.monthly_salary;
    const salaryTakeHome = salaryGross * taxMultiplier;
    const percent = expensePercentage(settings, years);
    const inflationFactor = expenseGrowth ** years;
    const plannedMonthlyExpenses = Math.max(0, settings.monthly_expenses - monthlyCut)
      * inflationFactor * percent / 100;
    const redirectedExpenseCut = monthlyCut * inflationFactor * percent / 100;
    const oneTimeExpense = expenseEvents.get(monthKey(at.year, at.month)) || 0;
    yearlyEvents.set(years, (yearlyEvents.get(years) || 0) + oneTimeExpense);
    const salarySurplus = Math.max(0, salaryTakeHome - plannedMonthlyExpenses - oneTimeExpense);
    const salaryContribution = Math.min(
      salarySurplus,
      salaryTakeHome * salaryInvestmentRate / 100 + redirectedExpenseCut
    );
    annualUnallocatedSalarySurplus += Math.max(0, salarySurplus - salaryContribution);
    let windfallContribution = 0;
    if (at.month % 3 === 0) windfallContribution += compensation.quarterly_rsu * taxMultiplier;
    if (at.month === settings.bonus_month) windfallContribution += compensation.annual_bonus * taxMultiplier;

    balance *= 1 + monthlyReturn;
    const shortfall = Math.max(0, plannedMonthlyExpenses + oneTimeExpense + salaryContribution - salaryTakeHome);
    const afterCashFlow = balance + salaryContribution + windfallContribution - shortfall;
    if (afterCashFlow < 0) unfundedExpenses += -afterCashFlow;
    balance = Math.max(0, afterCashFlow);

    if (month % 12 === 0) {
      const monthlyExpenses = plannedMonthlyExpenses;
      const targetCorpus = monthlyExpenses * 12 / (settings.swr / 100);
      rows.push({
        years,
        calendarYear: at.year,
        calendarMonth: at.month,
        grossMonthlySalary: salaryGross,
        takeHomeMonthlySalary: salaryTakeHome,
        quarterlyRsu: compensation.quarterly_rsu,
        annualBonus: compensation.annual_bonus,
        expensePercentage: percent,
        monthlyExpenses,
        oneTimeCosts: yearlyEvents.get(years) || 0,
        balance,
        netWorthChange: balance - previousYearBalance,
        targetCorpus,
        progress: targetCorpus > 0 ? balance / targetCorpus * 100 : null,
        unfundedExpenses,
        unallocatedSalarySurplus: annualUnallocatedSalarySurplus,
      });
      previousYearBalance = balance;
      annualUnallocatedSalarySurplus = 0;
    }
  }

  return {
    monthlyTakeHome,
    quarterlyRsuNet,
    annualBonusNet,
    annualTakeHome: monthlyTakeHome * 12 + quarterlyRsuNet * 4 + annualBonusNet,
    compensationSchedule,
    rows,
  };
}

function targetReached(projection, targetYear) {
  const target = projection.rows[targetYear - 1];
  return target && target.unfundedExpenses <= 0.01 && target.balance >= target.targetCorpus;
}

function estimateRunway(corpus, monthlyExpense, settings, target) {
  const expensesByMonth = plannedExpenseEventsByMonth(settings);
  const endMonthIndex = target.calendarYear * 12 + target.calendarMonth - 1;
  const hasFutureEvents = Array.from(expensesByMonth.keys()).some(key => {
    const [year, month] = key.split('-').map(Number);
    return year * 12 + month - 1 > endMonthIndex;
  });
  if (monthlyExpense <= 0 && !hasFutureEvents) return { years: null, depleted: false };
  if (corpus <= 0) return { years: 0, depleted: true };

  const monthlyReturn = (1 + settings.return_rate / 100) ** (1 / 12) - 1;
  const annualInflation = 1 + settings.inflation_rate / 100;
  let balance = corpus;
  for (let month = 1; month <= MAX_RUNWAY_YEARS * 12; month += 1) {
    const monthIndex = endMonthIndex + month;
    const year = Math.floor(monthIndex / 12);
    const monthOfYear = monthIndex % 12 + 1;
    balance = balance * (1 + monthlyReturn)
      - monthlyExpense * annualInflation ** (month / 12)
      - (expensesByMonth.get(monthKey(year, monthOfYear)) || 0);
    if (balance <= 0) return { years: month / 12, depleted: true };
  }
  return { years: MAX_RUNWAY_YEARS, depleted: false };
}

function requiredSalaryRate(settings) {
  if (targetReached(simulateFirePlan(settings, 0), settings.target_years)) return 0;
  if (!targetReached(simulateFirePlan(settings, 100), settings.target_years)) return null;
  let low = 0;
  let high = 100;
  for (let step = 0; step < 24; step += 1) {
    const middle = (low + high) / 2;
    if (targetReached(simulateFirePlan(settings, middle), settings.target_years)) high = middle;
    else low = middle;
  }
  return high;
}

function expenseCutToReachFire(settings) {
  const reaches = cut => targetReached(
    simulateFirePlan(settings, settings.salary_investment_rate, cut),
    settings.target_years
  );
  if (reaches(0)) return 0;
  if (settings.monthly_expenses <= 0 || !reaches(settings.monthly_expenses)) return null;
  let low = 0;
  let high = settings.monthly_expenses;
  for (let step = 0; step < 24; step += 1) {
    const middle = (low + high) / 2;
    if (reaches(middle)) high = middle;
    else low = middle;
  }
  return high;
}

function varianceMarkup(actual, planned, kind) {
  if (actual === null) return '—';
  const difference = actual - planned;
  if (Math.abs(difference) < 0.005) return '<span class="fire-variance on-track">On plan</span>';
  const bad = kind === 'expense' ? difference > 0 : difference < 0;
  const label = kind === 'expense'
    ? (difference > 0 ? 'over' : 'under')
    : (difference < 0 ? 'short' : 'ahead');
  const amount = `${difference > 0 ? '+' : '−'}${money.format(Math.abs(difference))}`;
  return `<span class="fire-variance ${bad ? 'off-track' : 'on-track'}">${amount} ${label}</span>`;
}

function trackerMonthPlan(settings, projection, year, month) {
  const currentYear = new Date().getFullYear();
  const now = new Date();
  const monthOffset = (year - currentYear) * 12 + month - (now.getMonth() + 1);
  const projectionYear = Math.max(1, Math.ceil(Math.max(0, monthOffset) / 12));
  let monthlyExpenses;
  if (monthOffset > 0 && projectionYear <= projection.rows.length) {
    monthlyExpenses = projection.rows[projectionYear - 1].monthlyExpenses;
  } else if (monthOffset > 0) {
    const lastRow = projection.rows[projection.rows.length - 1];
    monthlyExpenses = lastRow.monthlyExpenses
      * (1 + settings.inflation_rate / 100) ** (projectionYear - projection.rows.length);
  } else {
    monthlyExpenses = settings.monthly_expenses;
  }

  const salaryIndex = monthOffset - 1;
  const compensation = salaryIndex >= 0
    ? projection.compensationSchedule[Math.min(salaryIndex, projection.compensationSchedule.length - 1)]
    : settings;
  const salaryGross = compensation.monthly_salary;
  const oneTimeExpense = settings.planned_expenses
    .filter(event => event.year === year && event.month === month)
    .reduce((sum, event) => sum + event.amount, 0);
  const salaryTakeHome = salaryGross * (1 - settings.tax_rate / 100);
  const salarySurplus = Math.max(0, salaryTakeHome - monthlyExpenses - oneTimeExpense);
  let plannedInvestment = Math.min(
    salarySurplus,
    salaryTakeHome * settings.salary_investment_rate / 100
  );
  if (month % 3 === 0) plannedInvestment += compensation.quarterly_rsu * (1 - settings.tax_rate / 100);
  if (month === settings.bonus_month) plannedInvestment += compensation.annual_bonus * (1 - settings.tax_rate / 100);
  return { monthlyExpenses, plannedExpense: monthlyExpenses + oneTimeExpense, plannedInvestment };
}

function renderMonthlySummary(settings, projection, year, months) {
  const plan = Array.from({ length: 12 }, (_, index) => trackerMonthPlan(settings, projection, year, index + 1));
  const fullYearExpenses = plan.reduce((sum, month) => sum + month.plannedExpense, 0);
  const fullYearInvestments = plan.reduce((sum, month) => sum + month.plannedInvestment, 0);
  const recorded = months.filter(month => month.has_data);
  const actualExpenses = recorded.reduce((sum, month) => sum + month.expenses, 0);
  const actualInvestments = recorded.reduce((sum, month) => sum + month.invested, 0);
  const plannedRecordedExpenses = recorded.reduce((sum, month) => sum + plan[month.month - 1].plannedExpense, 0);
  const plannedRecordedInvestments = recorded.reduce((sum, month) => sum + plan[month.month - 1].plannedInvestment, 0);
  const expenseOverrun = Math.max(0, actualExpenses - plannedRecordedExpenses);
  const currentYear = new Date().getFullYear();
  const remainingMonths = year < currentYear
    ? 0
    : year === currentYear
      ? 12 - (new Date().getMonth() + 1)
      : 12;
  let cutText;
  let cutDetail;
  if (!recorded.length) {
    cutText = '—';
    cutDetail = 'Import ledger activity to calculate your expense gap.';
  } else if (expenseOverrun <= 0) {
    cutText = money.format(0);
    cutDetail = 'No expense cut is needed to stay on budget so far.';
  } else if (remainingMonths > 0) {
    cutText = `${money.format(expenseOverrun / remainingMonths)}/month`;
    cutDetail = `Trim this much from each of the ${remainingMonths} remaining months to return to the annual plan.`;
  } else {
    cutText = money.format(expenseOverrun);
    cutDetail = 'This is the amount the year ended over its planned expense budget.';
  }

  const fireCut = expenseCutToReachFire(settings);
  let fireCutText = 'Not achievable';
  let fireCutDetail = 'Review the salary schedule, one-time costs, horizon, or return assumptions.';
  if (fireCut !== null) {
    const target = projection.rows[settings.target_years - 1];
    const targetYearCut = fireCut * (1 + settings.inflation_rate / 100) ** settings.target_years
      * target.expensePercentage / 100;
    fireCutText = `${money.format(fireCut)}/month today`;
    fireCutDetail = fireCut === 0
      ? 'No expense cut is needed to meet the selected FIRE target.'
      : `Cut about ${money.format(targetYearCut)}/month in year ${settings.target_years}, and invest that difference.`;
  }

  $('#fireTrackerSummary').innerHTML = `
    <article class="fire-summary-card"><p>Full-year planned expenses</p><strong>${money.format(fullYearExpenses)}</strong><small>Actual: ${recorded.length ? money.format(actualExpenses) : '—'} across ${recorded.length} ledger months; ${varianceMarkup(recorded.length ? actualExpenses : null, plannedRecordedExpenses, 'expense')}</small></article>
    <article class="fire-summary-card"><p>Full-year planned investments</p><strong>${money.format(fullYearInvestments)}</strong><small>Actual: ${recorded.length ? money.format(actualInvestments) : '—'} across ${recorded.length} ledger months; ${varianceMarkup(recorded.length ? actualInvestments : null, plannedRecordedInvestments, 'investment')}</small></article>
    <article class="fire-summary-card"><p>Expense cut to get back on plan</p><strong>${cutText}</strong><small>${cutDetail}</small></article>
    <article class="fire-summary-card"><p>Expense cut to reach FIRE in year ${settings.target_years}</p><strong>${fireCutText}</strong><small>${fireCutDetail}</small></article>`;
}

function renderMonthlyTracker() {
  if (!monthlyData) return;
  if (!planIsValid()) {
    $('#fireMonthlyRows').innerHTML = '<tr><td colspan="7">Enter valid plan values to calculate monthly targets.</td></tr>';
    $('#fireTrackerSummary').innerHTML = '';
    return;
  }
  const settings = readSettings();
  const projection = simulateFirePlan(settings);
  const year = Number($('#fireTrackerYear').value) || monthlyData.year;
  const monthRows = new Map(monthlyData.months.map(row => [row.month, row]));
  const rows = Array.from({ length: 12 }, (_, index) => {
    const month = index + 1;
    const actual = monthRows.get(month);
    const plan = trackerMonthPlan(settings, projection, year, month);
    const actualExpense = actual?.has_data ? actual.expenses : null;
    const actualInvestment = actual?.has_data ? actual.invested : null;
    return `<tr><td>${monthNames[month - 1].slice(0, 3)}</td><td>${money.format(plan.plannedExpense)}</td><td>${actualExpense === null ? '—' : money.format(actualExpense)}</td><td>${varianceMarkup(actualExpense, plan.plannedExpense, 'expense')}</td><td>${money.format(plan.plannedInvestment)}</td><td>${actualInvestment === null ? '—' : money.format(actualInvestment)}</td><td>${varianceMarkup(actualInvestment, plan.plannedInvestment, 'investment')}</td></tr>`;
  });
  $('#fireMonthlyRows').innerHTML = rows.join('');
  $('#fireTrackerSummary').innerHTML = '';
  renderMonthlySummary(settings, projection, year, monthlyData.months);
  $('#fireTrackerStatus').textContent = `Actual spending excludes ignored/duplicate transactions and Investments-category rows; refunds reduce spending. Actual investments include debit transactions categorized as Investments. Past-year targets use today's plan assumptions.`;
}

function planIsValid() {
  return $('#firePlanForm').checkValidity()
    && Array.from(document.querySelectorAll('.fire-expense-percent')).every(input => input.checkValidity());
}

function renderProjection() {
  refreshExpenseEstimate();
  if (!planIsValid()) {
    $('#fireProjections').innerHTML = '<tr><td colspan="14">Enter valid values to see the projection.</td></tr>';
    [
      'fireNetSalary',
      'fireNetRsu',
      'fireNetBonus',
      'fireAnnualNet',
      'fireProjectedTarget',
      'fireTargetCorpus',
      'fireTargetMultiple',
      'fireRequiredRate',
      'fireSustainableExpense',
      'fireSustainableGap',
      'fireRunway',
      'fireSustainableCaption',
      'fireSustainableGapCaption',
      'fireRunwayCaption',
    ].forEach(id => { $('#' + id).textContent = '—'; });
    $('#fireSustainableGap').classList.remove('above-plan', 'below-plan');
    renderMonthlyTracker();
    return;
  }

  const settings = readSettings();
  const projection = simulateFirePlan(settings);
  const target = projection.rows[settings.target_years - 1];
  $('#fireNetSalary').textContent = money.format(projection.monthlyTakeHome);
  $('#fireNetRsu').textContent = money.format(projection.quarterlyRsuNet);
  $('#fireNetBonus').textContent = money.format(projection.annualBonusNet);
  $('#fireAnnualNet').textContent = money.format(projection.annualTakeHome);
  $('#fireProjectedTarget').textContent = money.format(target.balance);
  $('#fireProjectionCaption').textContent = `Projected net worth at year ${target.years}`;
  $('#fireTargetCorpus').textContent = money.format(target.targetCorpus);
  $('#fireTargetCaption').textContent = `Based on ${money.format(target.monthlyExpenses)}/month expenses in year ${target.years}`;
  const expenseMultiple = target.monthlyExpenses > 0
    ? target.targetCorpus / (target.monthlyExpenses * 12)
    : null;
  $('#fireTargetMultiple').textContent = expenseMultiple === null
    ? 'Set monthly expenses to calculate your annual-expense multiple.'
    : `${expenseMultiple.toFixed(1).replace(/\.0$/, '')}× year-${target.years} annual expenses at your SWR`;

  const sustainableMonthlyExpense = target.balance * settings.swr / 100 / 12;
  $('#fireSustainableExpense').textContent = money.format(sustainableMonthlyExpense);
  $('#fireSustainableCaption').textContent = `Monthly portfolio withdrawal at ${settings.swr}% SWR in year ${target.years}.`;
  const sustainableGap = sustainableMonthlyExpense - target.monthlyExpenses;
  const sustainableGapElement = $('#fireSustainableGap');
  sustainableGapElement.textContent = `${sustainableGap >= 0 ? '+' : '−'}${money.format(Math.abs(sustainableGap))}`;
  sustainableGapElement.classList.toggle('above-plan', sustainableGap >= 0);
  sustainableGapElement.classList.toggle('below-plan', sustainableGap < 0);
  $('#fireSustainableGapCaption').textContent = sustainableGap >= 0
    ? 'per month above planned expenses'
    : 'per month below planned expenses';
  const runway = estimateRunway(target.balance, target.monthlyExpenses, settings, target);
  $('#fireRunway').textContent = runway.years === null
    ? 'No planned withdrawals'
    : runway.depleted
      ? `${runway.years.toFixed(1)} years`
      : `${MAX_RUNWAY_YEARS}+ years`;
  $('#fireRunwayCaption').textContent = runway.depleted
    ? 'Estimated until depletion with no further income.'
    : runway.years === null
      ? 'Enter planned expenses to estimate portfolio runway.'
      : `Not depleted within the ${MAX_RUNWAY_YEARS}-year estimate; assumes no future income.`;

  const requiredRate = requiredSalaryRate(settings);
  $('#fireRequiredRate').textContent = requiredRate === null ? 'Not achievable' : `${requiredRate.toFixed(1)}%`;
  $('#fireRequiredCaption').textContent = requiredRate === null
    ? 'Even investing 100% of take-home salary cannot reach the target under current assumptions.'
    : 'Of take-home salary at each scheduled salary level; RSUs and bonus are invested.';

  $('#fireProjections').innerHTML = projection.rows.map(row => {
    const change = `${row.netWorthChange >= 0 ? '+' : '−'}${money.format(Math.abs(row.netWorthChange))}`;
    const changeClass = row.netWorthChange < 0 ? 'off-track' : 'on-track';
    const progress = row.progress === null ? '—' : `${row.progress.toFixed(1)}%`;
    const percent = settings.annual_expense_percentages[String(row.years)] ?? 100;
    return `<tr>
      <td>Year ${row.years} <small>${row.calendarYear}</small></td>
      <td>${money.format(row.grossMonthlySalary)}</td>
      <td>${money.format(row.takeHomeMonthlySalary)}</td>
      <td>${money.format(row.quarterlyRsu)}</td>
      <td>${money.format(row.annualBonus)}</td>
      <td><input type="number" class="fire-expense-percent" data-year="${row.years}" min="0" max="300" step="0.1" value="${percent}" aria-label="Planned expense percentage for year ${row.years}"></td>
      <td>${money.format(row.monthlyExpenses)}</td>
      <td>${money.format(row.oneTimeCosts)}</td>
      <td><span class="fire-variance ${changeClass}">${change}</span></td>
      <td>${money.format(row.balance)}</td>
      <td>${money.format(row.targetCorpus)}</td>
      <td>${progress}</td>
      <td>${money.format(row.unfundedExpenses)}</td>
      <td>${money.format(row.unallocatedSalarySurplus)}</td>
    </tr>`;
  }).join('');

  const status = target.unfundedExpenses > 0
    ? `Projected net worth reaches zero and leaves ${money.format(target.unfundedExpenses)} of expenses unfunded by year ${target.years}.`
    : target.progress === null
      ? 'Set monthly expenses to calculate your FIRE corpus.'
      : target.progress >= 100
        ? `At the current assumptions, you reach the target in year ${target.years}.`
        : `At the current savings rate, year ${target.years} projection covers ${target.progress.toFixed(1)}% of its FIRE target.`;
  $('#fireProjectionNote').textContent = status;
  renderMonthlyTracker();
}

function nextCalendarMonth() {
  const date = new Date();
  return new Date(date.getFullYear(), date.getMonth() + 1, 1);
}

function markPlanUnsaved() {
  renderProjection();
  $('#fireSaveStatus').textContent = 'Unsaved changes.';
}

function friendlyApiError(error) {
  return error.message === 'Unknown API route'
    ? 'This running Spendlight server is older than the FIRE planner. Restart app.py, then reload this page.'
    : error.message;
}

async function saveFirePlan() {
  const form = $('#firePlanForm');
  if (!planIsValid()) {
    form.reportValidity();
    $('#fireSaveStatus').textContent = 'Complete valid planner fields before saving.';
    return false;
  }
  const saveStatus = $('#fireSaveStatus');
  const settingsToSave = readSettings();
  const cacheError = saveExpenseEstimatorCache(settingsToSave);
  saveStatus.textContent = 'Saving FIRE plan…';
  try {
    const data = await api('/api/fire-plan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(settingsToSave),
    });
    const serverSettings = data.settings || {};
    const serverSavedCategories = Array.isArray(serverSettings.expense_categories)
      && serverSettings.expense_categories.length > 0;
    applySettings({
      ...settingsToSave,
      ...serverSettings,
      ...(!serverSavedCategories ? {
        expense_categories: settingsToSave.expense_categories,
        expense_category_default_inflation: settingsToSave.expense_category_default_inflation,
      } : {}),
    });
    renderProjection();
    saveStatus.textContent = serverSavedCategories
      ? 'FIRE plan saved locally.'
      : cacheError
        ? `FIRE plan saved, but ${cacheError} Restart app.py to enable category persistence.`
        : 'FIRE plan saved. Category details are retained in this browser; restart app.py to save them in the database.';
    return true;
  } catch (error) {
    saveStatus.textContent = cacheError
      ? `Could not save your FIRE plan: ${friendlyApiError(error)} ${cacheError}`
      : `Could not save your FIRE plan: ${friendlyApiError(error)} Category details are retained in this browser.`;
    return false;
  }
}

async function loadMonthlyTracker(requestedYear = null) {
  const request = ++monthlyRequest;
  const year = requestedYear || Number($('#fireTrackerYear').value) || new Date().getFullYear();
  try {
    const data = await api(`/api/fire-plan/monthly?year=${year}`);
    if (request !== monthlyRequest) return;
    const select = $('#fireTrackerYear');
    select.innerHTML = data.years.map(value => `<option value="${value}">${value}</option>`).join('');
    select.value = String(data.year);
    monthlyData = data;
    renderMonthlyTracker();
  } catch (error) {
    if (request !== monthlyRequest) return;
    $('#fireTrackerStatus').textContent = `Could not load monthly ledger activity: ${friendlyApiError(error)}`;
    $('#fireMonthlyRows').innerHTML = '<tr><td colspan="7">Monthly actuals are unavailable.</td></tr>';
    $('#fireTrackerSummary').innerHTML = '';
  }
}

export async function loadFirePlan() {
  if (initialized) return;
  try {
    const data = await api('/api/fire-plan');
    applySettings(data.settings || defaults);
    initialized = true;
    $('#fireSaveStatus').textContent = data.settings
      ? 'Loaded your locally saved FIRE plan.'
      : 'Using starter assumptions; save your plan to keep it on this device.';
    if (expenseEstimatorCacheReadError) {
      $('#fireSaveStatus').textContent += ` ${expenseEstimatorCacheReadError}`;
    }
    renderProjection();
    await loadMonthlyTracker();
  } catch (error) {
    const message = friendlyApiError(error);
    $('#fireSaveStatus').textContent = `Could not load your saved FIRE plan: ${message}`;
    $('#fireTrackerStatus').textContent = `Monthly tracker unavailable: ${message}`;
    $('#fireMonthlyRows').innerHTML = '<tr><td colspan="7">Restart Spendlight and reload to load saved plan data.</td></tr>';
  }
}

export function initFirePlanner() {
  const form = $('#firePlanForm');
  form.addEventListener('input', () => {
    renderProjection();
    $('#fireSaveStatus').textContent = 'Unsaved changes.';
  });
  form.addEventListener('change', () => {
    renderProjection();
    $('#fireSaveStatus').textContent = 'Unsaved changes.';
  });

  $('#fireHorizonYears').addEventListener('change', () => {
    setTargetOptions(Number($('#fireHorizonYears').value), Number($('#fireTargetYears').value));
    annualExpensePercentages = Object.fromEntries(
      Array.from({ length: Number($('#fireHorizonYears').value) }, (_, index) => {
        const year = String(index + 1);
        return [year, annualExpensePercentages[year] ?? 100];
      })
    );
    markPlanUnsaved();
  });

  $('#fireProjections').addEventListener('change', event => {
    const input = event.target.closest('.fire-expense-percent');
    if (!input) return;
    annualExpensePercentages[input.dataset.year] = Number(input.value);
    markPlanUnsaved();
  });

  $('#addSalaryChange').addEventListener('click', () => {
    const next = nextCalendarMonth();
    salaryChanges.push({
      year: next.getFullYear(),
      month: next.getMonth() + 1,
      monthly_salary: Number($('#fireSalary').value) || 0,
    });
    renderEventEditors();
    markPlanUnsaved();
  });
  $('#fireSalaryChanges').addEventListener('click', event => {
    const button = event.target.closest('[data-remove-salary]');
    if (!button) return;
    salaryChanges.splice(Number(button.dataset.removeSalary), 1);
    renderEventEditors();
    markPlanUnsaved();
  });

  $('#addPlannedExpense').addEventListener('click', () => {
    const now = new Date();
    plannedExpenses.push({
      name: '',
      year: now.getFullYear() + 1,
      month: 12,
      amount: 1000,
    });
    renderEventEditors();
    markPlanUnsaved();
  });
  $('#firePlannedExpenses').addEventListener('click', event => {
    const button = event.target.closest('[data-remove-expense]');
    if (!button) return;
    plannedExpenses.splice(Number(button.dataset.removeExpense), 1);
    renderEventEditors();
    markPlanUnsaved();
  });

  $('#addFireExpenseCategory').addEventListener('click', () => {
    readExpenseCategoryRows();
    expenseCategories.push({
      name: 'Other',
      monthly_amount: null,
      inflation_rate: null,
      notes: '',
      is_custom: true,
    });
    renderExpenseCategoryEditor();
    markPlanUnsaved();
  });
  $('#fireExpenseCategories').addEventListener('click', event => {
    const button = event.target.closest('[data-remove-category]');
    if (!button) return;
    readExpenseCategoryRows();
    expenseCategories.splice(Number(button.dataset.removeCategory), 1);
    renderExpenseCategoryEditor();
    markPlanUnsaved();
  });
  $('#applyFireExpenseEstimate').addEventListener('click', applyExpenseEstimate);

  $('#fireTrackerYear').addEventListener('change', () => loadMonthlyTracker(Number($('#fireTrackerYear').value)));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    await saveFirePlan();
  });
}
