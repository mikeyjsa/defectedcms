document.querySelectorAll('form[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
document.querySelector('[data-print]')?.addEventListener('click', () => window.print());
document.querySelector('[data-copy]')?.addEventListener('focus', event => event.target.select());
document.querySelectorAll('input[name=start]').forEach(start => {
  start.addEventListener('change', () => {
    const end = start.form.elements.end;
    if (!end.value || end.value < start.value) end.value = start.value;
  });
});
