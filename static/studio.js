document.querySelectorAll('form[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
document.querySelector('[data-copy]')?.addEventListener('focus', event => event.target.select());
document.querySelectorAll('input[name=start]').forEach(start => {
  start.addEventListener('change', () => {
    const end = start.form.elements.end;
    if (!end.value || end.value < start.value) end.value = start.value;
  });
});
document.querySelectorAll('[data-cash-chart]').forEach(chart => {
  const select = chart.querySelector('[data-chart-select]');
  if (!select) return;
  const groups = chart.querySelectorAll('[data-chart-group]');
  const showSelection = () => {
    groups.forEach(group => { group.hidden = group.dataset.chartGroup !== select.value; });
  };
  select.closest('label').hidden = false;
  select.addEventListener('change', showSelection);
  showSelection();
});
const randFormat = new Intl.NumberFormat('en-ZA', {style:'currency',currency:'ZAR'});
document.querySelectorAll('[data-expense-total]').forEach(output => {
  const form = output.form;
  const quantity = form.elements.quantity;
  const unitCost = form.elements.unit_cost;
  function updateTotal() {
    if (!quantity.value || !unitCost.value || !quantity.validity.valid || !unitCost.validity.valid) {
      output.value = '—';
      return;
    }
    const scaledQuantity = BigInt(Math.round(quantity.valueAsNumber * 1000));
    const cents = BigInt(Math.round(unitCost.valueAsNumber * 100));
    output.value = randFormat.format(Number((scaledQuantity * cents + 500n) / 1000n) / 100);
  }
  quantity.addEventListener('input', updateTotal);
  unitCost.addEventListener('input', updateTotal);
  updateTotal();
});
document.querySelectorAll('[data-linked-prediction]').forEach(hint => {
  const select = hint.closest('form').elements.forecast_id;
  select.addEventListener('change', () => {
    const {predictedTotal, predictedUnits} = select.selectedOptions[0].dataset;
    hint.hidden = !predictedTotal;
    hint.textContent = predictedTotal ? 'Predicted total: ' + predictedTotal + (predictedUnits ? ' (' + predictedUnits + ')' : '') : '';
  });
});
