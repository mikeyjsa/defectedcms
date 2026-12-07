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
