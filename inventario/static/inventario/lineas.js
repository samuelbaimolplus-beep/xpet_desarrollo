document.addEventListener('click', (event) => {
  const add = event.target.closest('[data-add-line]');
  if (!add) return;
  const root = document.getElementById(add.dataset.addLine);
  const total = root.querySelector('input[name$="-TOTAL_FORMS"]');
  const template = root.querySelector('template[data-empty-form]');
  const html = template.innerHTML.replaceAll('__prefix__', total.value);
  const holder = document.createElement('div');
  holder.className = 'line-item row g-2 align-items-end border-top pt-3 mt-3';
  holder.innerHTML = html;
  root.querySelector('[data-lines]').append(holder);
  total.value = Number(total.value) + 1;
});
