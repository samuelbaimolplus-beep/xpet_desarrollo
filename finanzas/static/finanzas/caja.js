(() => {
  const money = value => `Bs ${new Intl.NumberFormat("es-BO", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value)}`;
  const signedMoney = value => `${value > 0 ? "+" : value < 0 ? "-" : ""}${money(Math.abs(value))}`;

  const countForm = document.querySelector("[data-cash-count-form]");
  if (!countForm) return;

  const rows = [...countForm.querySelectorAll("[data-arqueo-row]")];
  const overallStatus = document.querySelector("#overall-status");
  const totalCounted = document.querySelector("#total-counted");
  const totalDifference = document.querySelector("#total-difference");

  function updateCount() {
    let expectedTotal = 0;
    let countedTotal = 0;
    let complete = true;
    let hasShortage = false;
    let hasSurplus = false;

    for (const row of rows) {
      const expected = Number(row.dataset.esperado);
      const input = row.querySelector("[data-counted-medium]");
      const differenceCell = row.querySelector("[data-difference]");
      const statusCell = row.querySelector("[data-status]");
      const raw = input.value.trim();

      expectedTotal += expected;
      if (raw === "" || !Number.isFinite(Number(raw))) {
        complete = false;
        differenceCell.textContent = "Sin registrar";
        statusCell.textContent = "Completa el arqueo";
        row.classList.remove("table-danger", "table-success", "table-warning");
        continue;
      }

      const counted = Number(raw);
      const difference = Math.round((counted - expected) * 100) / 100;
      countedTotal += counted;
      differenceCell.textContent = signedMoney(difference);
      row.classList.remove("table-danger", "table-success", "table-warning");
      if (difference < 0) {
        hasShortage = true;
        statusCell.textContent = "Falta dinero";
        row.classList.add("table-danger");
      } else if (difference > 0) {
        hasSurplus = true;
        statusCell.textContent = "Sobra dinero";
        row.classList.add("table-warning");
      } else {
        statusCell.textContent = "Cuadra";
        row.classList.add("table-success");
      }
    }

    totalCounted.textContent = money(countedTotal);
    if (!complete) {
      totalDifference.textContent = "Sin registrar";
      overallStatus.textContent = "Completa todos los medios";
      return;
    }

    const difference = Math.round((countedTotal - expectedTotal) * 100) / 100;
    totalDifference.textContent = signedMoney(difference);
    if (hasShortage && hasSurplus) {
      overallStatus.textContent = "Hay faltantes y sobrantes entre medios";
    } else if (hasShortage) {
      overallStatus.textContent = "Falta dinero";
    } else if (hasSurplus) {
      overallStatus.textContent = "Sobra dinero";
    } else {
      overallStatus.textContent = "Cuadra";
    }
  }

  countForm.addEventListener("input", updateCount);
  updateCount();
})();
