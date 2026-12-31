const moneyInCents = (value) => {
  const match = String(value).trim().match(/^(\d+)(?:\.(\d{0,2}))?$/);
  if (!match) return null;
  return BigInt(match[1]) * 100n + BigInt((match[2] || '').padEnd(2, '0') || '0');
};

const moneyFormatter = new Intl.NumberFormat('es-BO', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const formatMoney = (cents) => `Bs ${moneyFormatter.format(Number(cents) / 100)}`;

const refreshDistribution = (root) => {
  const form = root.closest('form');
  const amountInput = form.querySelector('#id_importe');
  const sessionSelect = form.querySelector('#id_sesion_caja');
  const amount = moneyInCents(amountInput.value);
  const balance = moneyInCents(root.dataset.balance);
  const lines = [...root.querySelectorAll('[data-payment-line]:not([hidden])')];
  const methods = lines.map((line) => line.querySelector('select[name$="-medio"]').value);
  const amounts = lines.map((line) => moneyInCents(line.querySelector('input[name$="-importe"]').value));
  const distributed = amounts.reduce((sum, value) => sum + (value ?? 0n), 0n);
  const hasEmptyLine = lines.some((line, index) => !methods[index] || amounts[index] === null || amounts[index] <= 0n);
  const hasDuplicateMethods = new Set(methods.filter(Boolean)).size !== methods.filter(Boolean).length;
  const hasOpenSessionOption = sessionSelect
    ? [...sessionSelect.options].some((option) => option.value !== '')
    : false;
  const hasSelectedSession = Boolean(sessionSelect && sessionSelect.value);
  const amountLabel = form.querySelector('[data-payment-amount]');
  const distributedLabel = form.querySelector('[data-distributed-total]');
  const status = form.querySelector('[data-distribution-status]');
  const submit = form.querySelector('button[type="submit"]');
  const setStatus = (message, style) => {
    status.textContent = message;
    status.className = `alert mt-3 mb-0 alert-${style}`;
  };

  amountLabel.textContent = amount === null ? 'Bs 0.00' : formatMoney(amount);
  distributedLabel.textContent = formatMoney(distributed);

  let ready = false;
  if (!hasOpenSessionOption) {
    setStatus('Abre una sesión de caja antes de registrar el pago.', 'warning');
  } else if (!hasSelectedSession) {
    setStatus('Selecciona una sesión de caja abierta antes de registrar el pago.', 'warning');
  } else if (amount === null || amount <= 0n) {
    setStatus('Ingresa un importe válido para el pago.', 'warning');
  } else if (balance !== null && amount > balance) {
    setStatus(`El pago supera el saldo pendiente de ${formatMoney(balance)}.`, 'danger');
  } else if (hasDuplicateMethods) {
    setStatus('Cada medio de pago debe aparecer una sola vez.', 'danger');
  } else if (distributed > amount) {
    setStatus(`Exceso distribuido: ${formatMoney(distributed - amount)}.`, 'danger');
  } else if (distributed < amount) {
    setStatus(`Falta distribuir ${formatMoney(amount - distributed)}.`, 'warning');
  } else if (hasEmptyLine || lines.length === 0) {
    setStatus('Completa o elimina las líneas vacías de medios de pago.', 'warning');
  } else {
    setStatus('Distribución completa. El pago puede registrarse.', 'success');
    ready = true;
  }

  if (form.dataset.submitting !== 'true') {
    submit.disabled = !ready;
  }
  return ready;
};

document.addEventListener('click', (event) => {
  if (!(event.target instanceof Element)) return;

  const add = event.target.closest('[data-add-medium]');
  if (add) {
    const root = document.getElementById(add.dataset.addMedium);
    const total = root.querySelector('input[name$="-TOTAL_FORMS"]');
    const template = root.querySelector('template[data-empty-form]');
    const row = document.createElement('template');
    row.innerHTML = template.innerHTML.replaceAll('__prefix__', total.value).trim();
    root.querySelector('[data-lines]').append(row.content.firstElementChild);
    total.value = String(Number(total.value) + 1);
    refreshDistribution(root);
    return;
  }

  const remove = event.target.closest('[data-remove-medium]');
  if (remove) {
    const root = remove.closest('#payment-lines');
    const line = remove.closest('[data-payment-line]');
    const deletion = line.querySelector('input[name$="-DELETE"]');
    deletion.value = 'on';
    line.hidden = true;
    refreshDistribution(root);
  }
});

document.querySelectorAll('#payment-lines').forEach((root) => {
  const form = root.closest('form');
  const submit = form.querySelector('button[type="submit"]');
  const defaultSubmitLabel = submit ? submit.textContent.trim() : 'Registrar pago';

  form.addEventListener('input', () => refreshDistribution(root));
  form.addEventListener('change', () => refreshDistribution(root));
  form.addEventListener('submit', (event) => {
    if (form.dataset.submitting === 'true') {
      event.preventDefault();
      return;
    }
    if (!refreshDistribution(root)) {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = 'true';
    if (submit) {
      submit.disabled = true;
      submit.textContent = 'Registrando pago…';
    }
  });

  window.addEventListener('pageshow', () => {
    if (form.dataset.submitting === 'true') {
      delete form.dataset.submitting;
      if (submit) submit.textContent = defaultSubmitLabel;
      refreshDistribution(root);
    }
  });

  refreshDistribution(root);
});
