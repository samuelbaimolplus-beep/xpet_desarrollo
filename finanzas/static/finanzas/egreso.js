(() => {
  const select = document.querySelector("#id_medio");
  const amount = document.querySelector("#id_importe");
  const availableText = document.querySelector("[data-egress-available]");
  const balancesElement = document.querySelector("#cash-balances");
  if (!select || !amount || !availableText || !balancesElement) return;

  const balances = JSON.parse(balancesElement.textContent);
  const labels = {
    EFECTIVO: "Efectivo",
    QR: "QR",
    TRANSFERENCIA: "Transferencia",
    TARJETA: "Tarjeta",
    OTRO: "Otro",
  };
  const formatMoney = value => `Bs ${new Intl.NumberFormat("es-BO", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value))}`;

  function updateAvailable() {
    const available = Number(balances[select.value] ?? 0);
    amount.max = String(available);
    availableText.textContent = `${labels[select.value]} disponible: ${formatMoney(available)}.`;
  }

  select.addEventListener("change", updateAvailable);
  updateAvailable();
})();
