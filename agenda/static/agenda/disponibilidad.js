(() => {
  const form = document.querySelector("[data-disponibilidad-url]");
  if (!form) return;

  const dateInput = form.querySelector('[name="fecha_reserva"]');
  const timeInput = form.querySelector('[name="hora_reserva"]');
  const serviceInputs = [...form.querySelectorAll('input[name="servicios"]')];
  const submitButton = form.querySelector('[data-submit-cita], button[type="submit"], button:not([type])');
  const submitFeedback = document.getElementById("submit-availability-feedback");
  const defaultSubmitLabel = submitButton ? submitButton.textContent.trim() : "Guardar cita";
  const panel = document.getElementById("availability-panel");
  const message = document.getElementById("availability-message");
  const appointmentsList = document.getElementById("availability-appointments");
  const gapsList = document.getElementById("availability-gaps");
  const hourResult = document.getElementById("availability-hour-result");
  let activeRequest;
  let requestNumber = 0;
  let debounceTimer;
  let isSubmitting = false;
  let validationState = { blocked: false, reason: "", target: null, key: null };

  function isoDate(value) {
    const match = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(value.trim());
    if (!match) return null;
    const [, day, month, year] = match;
    const parsed = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day)));
    if (
      parsed.getUTCFullYear() !== Number(year)
      || parsed.getUTCMonth() !== Number(month) - 1
      || parsed.getUTCDate() !== Number(day)
    ) return null;
    return `${year}-${month}-${day}`;
  }

  function timeIsValid(value) {
    return /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value);
  }

  function currentKey() {
    const selectedServices = serviceInputs
      .filter((input) => input.checked)
      .map((input) => input.value)
      .join(",");
    return `${dateInput.value.trim()}|${timeInput.value.trim()}|${selectedServices}`;
  }

  function setFieldInvalid(input, isInvalid) {
    if (!input) return;
    input.classList.toggle("is-invalid", Boolean(isInvalid));
    if (isInvalid) {
      input.setAttribute("aria-invalid", "true");
    } else {
      input.removeAttribute("aria-invalid");
    }
  }

  function applySubmitState({ blocked, reason = "", target = null, key = validationState.key }) {
    validationState = { blocked: Boolean(blocked), reason, target, key };
    if (submitButton && !isSubmitting) {
      submitButton.disabled = validationState.blocked;
      submitButton.setAttribute("aria-disabled", validationState.blocked ? "true" : "false");
      submitButton.title = validationState.blocked ? reason : "";
    }
    if (submitFeedback) {
      if (validationState.blocked && reason) {
        submitFeedback.hidden = false;
        submitFeedback.textContent = reason;
      } else {
        submitFeedback.hidden = true;
        submitFeedback.textContent = "";
      }
    }
  }

  function startSubmitting() {
    isSubmitting = true;
    if (submitButton) {
      submitButton.disabled = true;
      submitButton.setAttribute("aria-disabled", "true");
      submitButton.textContent = "Guardando cita…";
    }
    if (submitFeedback) {
      submitFeedback.hidden = true;
      submitFeedback.textContent = "";
    }
  }

  function addText(parent, tag, text, className) {
    const element = document.createElement(tag);
    element.textContent = text;
    if (className) element.className = className;
    parent.append(element);
    return element;
  }

  function showHourResult(valid, text) {
    hourResult.hidden = false;
    hourResult.className = `availability-hour-result alert ${valid ? "alert-success" : "alert-danger"}`;
    hourResult.textContent = text;
  }

  function renderAppointments(appointments) {
    appointmentsList.replaceChildren();
    if (!appointments.length) {
      addText(appointmentsList, "li", "No hay citas registradas en esta fecha.", "availability-empty");
      return;
    }

    for (const appointment of appointments) {
      const item = document.createElement("li");
      item.className = `availability-appointment ${appointment.ocupa_horario ? "is-occupied" : "is-cancelled"}`;
      const time = appointment.fin
        ? `${appointment.inicio}–${appointment.fin}`
        : `${appointment.inicio} · duración histórica desconocida`;
      addText(item, "strong", time);
      addText(
        item,
        "span",
        `Cita #${appointment.id} · ${appointment.mascota} · ${appointment.propietario}`,
      );
      const state = appointment.ocupa_horario
        ? `Ocupa horario · ${appointment.estado.toLowerCase()}`
        : "Cancelada · libera el horario";
      addText(item, "small", state);
      appointmentsList.append(item);
    }
  }

  function renderGaps(data) {
    gapsList.replaceChildren();
    const gaps = data.intervalos_libres;
    if (!gaps.length) {
      addText(gapsList, "li", "No hay intervalos libres entre citas en esta fecha.", "availability-empty");
      return;
    }

    for (const gap of gaps) {
      const item = document.createElement("li");
      item.className = `availability-gap ${gap.admite_cita ? "is-available" : "is-too-short"}`;
      const duration = `${gap.duracion_minutos} min`;
      addText(item, "strong", `Hueco ${gap.inicio}–${gap.fin} · ${duration}`);
      if (data.duracion_requerida === null) {
        addText(item, "span", "Selecciona servicios para comprobar si cabe la cita completa.");
      } else if (gap.admite_cita) {
        addText(
          item,
          "span",
          `Admite ${data.duracion_requerida} min. Inicios posibles: ${gap.inicio_sugerido}–${gap.ultimo_inicio}.`,
        );
        const button = addText(item, "button", `Usar inicio ${gap.inicio_sugerido}`, "btn btn-sm btn-outline-primary");
        button.type = "button";
        button.dataset.horaSugerida = gap.inicio_sugerido;
      } else {
        addText(
          item,
          "span",
          data.duracion_requerida === null
            ? "Selecciona servicios para comprobar si cabe la cita completa."
            : `No alcanza la duración requerida de ${data.duracion_requerida} min.`,
        );
      }
      gapsList.append(item);
    }
  }

  function updateMessage(data) {
    if (data.fecha_pasada) {
      message.className = "alert alert-danger py-2 mb-3";
      message.textContent = "No se pueden reservar citas en fechas pasadas. Selecciona hoy o una fecha futura.";
      return;
    }
    if (data.duracion_desconocida) {
      message.className = "alert alert-danger py-2 mb-3";
      message.textContent = "No se sugieren horarios porque una cita activa tiene duración histórica desconocida. La reserva de esta fecha requiere revisar esa cita.";
      return;
    }
    message.className = "alert alert-info py-2 mb-3";
    if (!data.citas.some((appointment) => appointment.ocupa_horario)) {
      message.textContent = "No hay citas que ocupen horario. Como no hay horarios de apertura o cierre configurados, ingresa manualmente la hora acordada.";
      return;
    }
    if (!data.intervalos_libres.length) {
      message.textContent = "Solo se muestran huecos entre citas; no se sugieren horarios antes de la primera ni después de la última sin conocer los horarios comerciales.";
      return;
    }
    if (data.duracion_requerida === null) {
      message.textContent = "Selecciona uno o más servicios para comprobar qué huecos admiten la duración completa.";
      return;
    }
    if (!data.intervalos_libres.some((gap) => gap.admite_cita)) {
      message.textContent = "Los huecos entre citas no admiten la duración completa de los servicios seleccionados.";
      return;
    }
    message.textContent = `Duración estimada: ${data.duracion_requerida} min. Cada hueco disponible ya descuenta el margen obligatorio de 5 min.`;
  }

  async function refreshAvailability({ force = false } = {}) {
    window.clearTimeout(debounceTimer);
    const key = currentKey();
    if (!force && key === validationState.key) {
      return;
    }
    const date = isoDate(dateInput.value);
    if (!date) {
      panel.hidden = true;
      setFieldInvalid(dateInput, false);
      setFieldInvalid(timeInput, false);
      applySubmitState({ blocked: false, reason: "", target: null, key });
      return;
    }
    panel.hidden = false;
    message.className = "alert alert-info py-2 mb-3";
    message.textContent = "Consultando citas e intervalos…";
    hourResult.hidden = true;
    applySubmitState({
      blocked: true,
      reason: "Verificando disponibilidad del horario seleccionado…",
      target: null,
      key: null,
    });
    if (activeRequest) activeRequest.abort();
    activeRequest = new AbortController();
    const currentRequest = ++requestNumber;
    const params = new URLSearchParams({ fecha: date });
    let serverErrorMessage = "";
    for (const input of serviceInputs) {
      if (input.checked) params.append("servicio", input.value);
    }

    const enteredTime = timeInput.value.trim();
    const invalidTime = enteredTime && !timeIsValid(enteredTime);
    if (enteredTime && !invalidTime) params.set("hora", enteredTime);

    try {
      const response = await fetch(`${form.dataset.disponibilidadUrl}?${params}`, {
        headers: { Accept: "application/json" },
        signal: activeRequest.signal,
      });
      const data = await response.json();
      if (currentRequest !== requestNumber) return;
      if (!response.ok) {
        serverErrorMessage = data.error || "No se pudo consultar la disponibilidad.";
        throw new Error(serverErrorMessage);
      }
      renderAppointments(data.citas);
      renderGaps(data);
      updateMessage(data);

      if (invalidTime) {
        showHourResult(false, "Ingresa la hora en formato de 24 horas HH:MM para verificarla.");
      } else if (data.hora_valida !== null) {
        showHourResult(data.hora_valida, data.mensaje_hora);
      }

      if (data.fecha_pasada) {
        setFieldInvalid(dateInput, true);
        setFieldInvalid(timeInput, Boolean(enteredTime));
        applySubmitState({
          blocked: true,
          reason: "No se pueden reservar citas en fechas pasadas.",
          target: dateInput,
          key,
        });
      } else if (data.duracion_desconocida) {
        setFieldInvalid(dateInput, true);
        setFieldInvalid(timeInput, false);
        applySubmitState({
          blocked: true,
          reason: "Hay una cita con duración histórica desconocida en esta fecha.",
          target: dateInput,
          key,
        });
      } else if (invalidTime) {
        setFieldInvalid(dateInput, false);
        setFieldInvalid(timeInput, true);
        applySubmitState({
          blocked: true,
          reason: "Ingresa la hora en formato de 24 horas HH:MM.",
          target: timeInput,
          key,
        });
      } else if (data.hora_valida === false) {
        setFieldInvalid(dateInput, false);
        setFieldInvalid(timeInput, true);
        applySubmitState({
          blocked: true,
          reason: data.mensaje_hora || "El horario seleccionado no está disponible.",
          target: timeInput,
          key,
        });
      } else {
        setFieldInvalid(dateInput, false);
        setFieldInvalid(timeInput, false);
        applySubmitState({ blocked: false, reason: "", target: null, key });
      }
    } catch (error) {
      if (error.name === "AbortError" || currentRequest !== requestNumber) return;
      console.error("Error al consultar la disponibilidad de citas:", error);
      message.className = "alert alert-danger py-2 mb-3";
      message.textContent = serverErrorMessage || "No se pudo consultar la disponibilidad. Revisa la conexión e inténtalo nuevamente.";
      appointmentsList.replaceChildren();
      gapsList.replaceChildren();
      applySubmitState({ blocked: false, reason: "", target: null, key });
    }
  }

  function scheduleRefresh() {
    window.clearTimeout(debounceTimer);
    if (isoDate(dateInput.value)) {
      applySubmitState({
        blocked: true,
        reason: "Verificando disponibilidad del horario seleccionado…",
        target: null,
        key: null,
      });
    }
    debounceTimer = window.setTimeout(refreshAvailability, 350);
  }

  dateInput.addEventListener("change", refreshAvailability);
  dateInput.addEventListener("input", scheduleRefresh);
  for (const input of serviceInputs) input.addEventListener("change", refreshAvailability);
  timeInput.addEventListener("input", scheduleRefresh);
  timeInput.addEventListener("change", refreshAvailability);

  form.addEventListener("submit", async (event) => {
    if (isSubmitting) {
      event.preventDefault();
      return;
    }
    const key = currentKey();
    if (validationState.key === key && validationState.blocked) {
      event.preventDefault();
      if (validationState.target) validationState.target.focus();
      return;
    }
    if (validationState.key !== key && isoDate(dateInput.value)) {
      event.preventDefault();
      await refreshAvailability();
      if (validationState.blocked) {
        if (validationState.target) validationState.target.focus();
        return;
      }
      startSubmitting();
      form.submit();
      return;
    }
    startSubmitting();
  });

  window.addEventListener("pageshow", () => {
    if (isSubmitting && submitButton) {
      isSubmitting = false;
      submitButton.textContent = defaultSubmitLabel;
      refreshAvailability();
    }
  });

  panel.addEventListener("click", (event) => {
    const button = event.target.closest("[data-hora-sugerida]");
    if (!button) return;
    timeInput.value = button.dataset.horaSugerida;
    timeInput.dispatchEvent(new Event("change", { bubbles: true }));
    timeInput.focus();
  });

  refreshAvailability();
})();
