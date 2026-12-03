const $ = (selector) => document.querySelector(selector);
const state = {
  rooms: [],
  groups: [],
  users: [],
  contacts: [],
  calendar: [],
  calendarError: "",
  calendarSort: { key: "startDate", direction: "asc" },
  bookings: [],
  availabilityMonth: new Date(new Date().getFullYear(), new Date().getMonth(), 1),
  managerToken: sessionStorage.getItem("managerToken") || "",
  toastTimer: null,
};
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.managerToken) headers["X-Manager-Token"] = state.managerToken;
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/login") {
      state.managerToken = "";
      sessionStorage.removeItem("managerToken");
      renderManagerAccess();
    }
    throw new Error(result.error || "Si è verificato un errore.");
  }
  return result;
}

function showToast(message, isError = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.toggle("error", isError);
  toast.classList.add("show");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.remove("show"), 3200);
}

function localDateValue(date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function formatDate(value) {
  return new Intl.DateTimeFormat("it-IT", {
    weekday: "short", day: "2-digit", month: "short", year: "numeric",
  }).format(new Date(`${value}T12:00:00`));
}

function formatCreatedAt(value) {
  if (!value) return "Non disponibile";
  const createdAt = new Date(value);
  if (Number.isNaN(createdAt.getTime())) return "Non disponibile";
  return new Intl.DateTimeFormat("it-IT", {
    day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
  }).format(createdAt);
}

function renderLastBookingUpdated(value) {
  const updatedAt = value ? new Date(value) : null;
  $("#last-booking-updated").textContent = updatedAt && !Number.isNaN(updatedAt.getTime())
    ? new Intl.DateTimeFormat("it-IT", { dateStyle: "medium", timeStyle: "short" }).format(updatedAt)
    : "Nessuna prenotazione";
}

function formatOccupiedTime(booking, date) {
  if (booking.startDate === booking.endDate) {
    return `${booking.startTime}–${booking.endTime}`;
  }
  if (date === booking.startDate) return `Dalle ${booking.startTime}`;
  if (date === booking.endDate) return `Fino alle ${booking.endTime}`;
  return "Tutto il giorno";
}

function italianHolidays(year) {
  const holidays = new Map();
  const addHoliday = (date, name) => {
    const existing = holidays.get(date);
    holidays.set(date, existing ? `${existing} · ${name}` : name);
  };
  [
    [0, 1, "Capodanno"],
    [0, 6, "Epifania"],
    [3, 25, "Liberazione"],
    [4, 1, "Festa del Lavoro"],
    [5, 2, "Festa della Repubblica"],
    [7, 15, "Ferragosto"],
    [10, 1, "Tutti i Santi"],
    [11, 8, "Immacolata Concezione"],
    [11, 25, "Natale"],
    [11, 26, "Santo Stefano"],
  ].forEach(([month, day, name]) => {
    addHoliday(localDateValue(new Date(year, month, day)), name);
  });
  const century = Math.floor(year / 100);
  const yearInCentury = year % 100;
  const yearIn19YearCycle = year % 19;
  const leapCentury = Math.floor(century / 4);
  const centuryRemainder = century % 4;
  const lunarCorrection = Math.floor((century + 8) / 25);
  const solarCorrection = Math.floor((century - lunarCorrection + 1) / 3);
  const epact = (19 * yearIn19YearCycle + century - leapCentury - solarCorrection + 15) % 30;
  const leapYearCorrection = Math.floor(yearInCentury / 4);
  const yearRemainder = yearInCentury % 4;
  const weekdayCorrection =
    (32 + 2 * centuryRemainder + 2 * leapYearCorrection - epact - yearRemainder) % 7;
  const fullMoonCorrection = Math.floor((yearIn19YearCycle + 11 * epact + 22 * weekdayCorrection) / 451);
  const easterMonth = Math.floor((epact + weekdayCorrection - 7 * fullMoonCorrection + 114) / 31);
  const easterDay = ((epact + weekdayCorrection - 7 * fullMoonCorrection + 114) % 31) + 1;
  const easterSunday = new Date(year, easterMonth - 1, easterDay);
  addHoliday(localDateValue(easterSunday), "Pasqua");
  easterSunday.setDate(easterSunday.getDate() + 1);
  addHoliday(localDateValue(easterSunday), "Lunedì dell'Angelo");
  return holidays;
}

function formatPeriod(booking) {
  return booking.startDate === booking.endDate
    ? formatDate(booking.startDate)
    : `${formatDate(booking.startDate)} – ${formatDate(booking.endDate)}`;
}

function roomOptions(selectedId = "") {
  return '<option value="">Seleziona la stanza</option>' + state.rooms.map((room) =>
    `<option value="${escapeHtml(room.id)}"${room.id === selectedId ? " selected" : ""}>${escapeHtml(room.name)}</option>`,
  ).join("");
}

function groupOptions(selectedName = "") {
  const groups = selectedName && !state.groups.includes(selectedName)
    ? [selectedName, ...state.groups]
    : state.groups;
  return '<option value="">Seleziona il gruppo parrocchiale</option>' + groups.map((group) =>
    `<option value="${escapeHtml(group)}"${group === selectedName ? " selected" : ""}>${escapeHtml(group)}</option>`,
  ).join("");
}

function directoryOptions(values, placeholder, selectedValue = "") {
  const options = selectedValue && !values.includes(selectedValue)
    ? [selectedValue, ...values]
    : values;
  return `<option value="">${escapeHtml(placeholder)}</option>` + options.map((value) =>
    `<option value="${escapeHtml(value)}"${value === selectedValue ? " selected" : ""}>${escapeHtml(value)}</option>`,
  ).join("");
}

function directoryChips(values, collection, emptyMessage) {
  if (!values.length) return `<p class="empty-note">${emptyMessage}</p>`;
  const labels = { groups: "gruppo", users: "utente", contacts: "referente" };
  return values.map((value) => `
    <span class="group-chip">
      <span>${escapeHtml(value)}</span>
      <button class="directory-remove" type="button" data-directory-remove="${collection}"
        data-directory-name="${escapeHtml(value)}" aria-label="Rimuovi ${labels[collection]} ${escapeHtml(value)}">×</button>
    </span>
  `).join("");
}

function renderDirectory() {
  $("#group").innerHTML = groupOptions();
  $("#edit-form").elements.groupName.innerHTML = groupOptions();
  $("#booking-form").elements.userName.innerHTML =
    directoryOptions(state.users, "Seleziona l'utenza");
  $("#edit-form").elements.userName.innerHTML =
    directoryOptions(state.users, "Seleziona l'utenza");
  $("#booking-form").elements.contactPerson.innerHTML =
    directoryOptions(state.contacts, "Seleziona il referente");
  $("#edit-form").elements.contactPerson.innerHTML =
    directoryOptions(state.contacts, "Seleziona il referente");
  $("#manager-groups").innerHTML = directoryChips(
    state.groups, "groups", "Non ci sono ancora gruppi: aggiungili qui sopra per renderli selezionabili.",
  );
  $("#manager-users").innerHTML = directoryChips(
    state.users, "users", "Aggiungi gli utenti che possono effettuare una prenotazione.",
  );
  $("#manager-contacts").innerHTML = directoryChips(
    state.contacts, "contacts", "Aggiungi i referenti disponibili per le prenotazioni.",
  );
}

function renderCalendar() {
  const query = $("#calendar-room-filter").value.trim().toLocaleLowerCase("it");
  const selectedDate = $("#calendar-date-filter").value;
  const bookings = state.calendar.filter((booking) => {
    const matchesRoom = booking.roomName.toLocaleLowerCase("it").includes(query);
    const matchesDate = !selectedDate
      || (booking.startDate <= selectedDate && booking.endDate >= selectedDate);
    return matchesRoom && matchesDate;
  });
  const sortValue = (booking) => {
    if (state.calendarSort.key === "time") {
      return `${booking.startTime || ""}-${booking.endTime || ""}`;
    }
    if (state.calendarSort.key === "createdAt") {
      const timestamp = Date.parse(booking.createdAt || "");
      return Number.isNaN(timestamp) ? null : timestamp;
    }
    return booking[state.calendarSort.key] || "";
  };
  bookings.sort((first, second) => {
    const firstValue = sortValue(first);
    const secondValue = sortValue(second);
    let comparison = 0;
    if (firstValue === null || secondValue === null) {
      if (firstValue !== secondValue) return firstValue === null ? 1 : -1;
    } else if (typeof firstValue === "number" && typeof secondValue === "number") {
      comparison = firstValue - secondValue;
    } else {
      comparison = String(firstValue).localeCompare(String(secondValue), "it", {
        sensitivity: "base",
      });
    }
    if (comparison) return comparison * (state.calendarSort.direction === "asc" ? 1 : -1);
    return first.startDate.localeCompare(second.startDate)
      || first.startTime.localeCompare(second.startTime)
      || first.roomName.localeCompare(second.roomName, "it")
      || first.id.localeCompare(second.id);
  });
  $("#calendar thead").querySelectorAll("th[data-sort]").forEach((heading) => {
    const active = heading.dataset.sort === state.calendarSort.key;
    heading.setAttribute(
      "aria-sort",
      active ? (state.calendarSort.direction === "asc" ? "ascending" : "descending") : "none",
    );
    heading.querySelector(".sort-indicator").textContent = active
      ? (state.calendarSort.direction === "asc" ? " ↑" : " ↓")
      : " ↕";
  });
  if (!bookings.length) {
    const message = state.calendar.length
      ? "Nessuna prenotazione corrisponde ai filtri."
      : "Non ci sono ancora stanze prenotate.";
    $("#calendar-bookings").innerHTML = `<tr><td class="table-empty" colspan="10">${message}</td></tr>`;
  } else {
    $("#calendar-bookings").innerHTML = bookings.map((booking) =>
      `<tr>
        <td><span class="room-name">${escapeHtml(booking.roomName)}</span></td>
        <td>${escapeHtml(formatDate(booking.startDate))}</td>
        <td>${escapeHtml(formatDate(booking.endDate))}</td>
        <td><span class="time-range">${escapeHtml(booking.startTime)} – ${escapeHtml(booking.endTime)}</span></td>
        <td>${escapeHtml(formatCreatedAt(booking.createdAt))}</td>
        <td>${escapeHtml(booking.groupName)}</td>
        <td>${escapeHtml(booking.eventDescription || "")}</td>
        <td>${escapeHtml(booking.userName)}</td>
        <td>${escapeHtml(booking.contactPerson)}</td>
        <td><button class="table-action" type="button" data-edit-id="${escapeHtml(booking.id)}">Modifica</button></td>
      </tr>`,
    ).join("");
  }
  renderAvailabilityCalendar();
}

function renderAvailabilityCalendar() {
  const roomId = $("#availability-room").value;
  const month = state.availabilityMonth;
  const year = month.getFullYear();
  const monthIndex = month.getMonth();
  const daysElement = $("#availability-days");
  const today = localDateValue(new Date());
  const currentMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
  const monthLabel = new Intl.DateTimeFormat("it-IT", {
    month: "long", year: "numeric",
  }).format(month);
  $("#availability-month").textContent =
    monthLabel.charAt(0).toLocaleUpperCase("it") + monthLabel.slice(1);
  $("#availability-previous").disabled = month <= currentMonth;

  if (state.calendarError) {
    daysElement.innerHTML =
      `<p class="availability-message">${escapeHtml(state.calendarError)}</p>`;
    return;
  }

  const dayCount = new Date(year, monthIndex + 1, 0).getDate();
  const firstDayOffset = (new Date(year, monthIndex, 1).getDay() + 6) % 7;
  const roomBookings = state.calendar.filter((booking) => booking.roomId === roomId);
  const holidays = italianHolidays(year);
  const cells = Array.from({ length: firstDayOffset }, () =>
    '<span class="availability-empty" aria-hidden="true"></span>',
  );
  for (let day = 1; day <= dayCount; day += 1) {
    const date = localDateValue(new Date(year, monthIndex, day));
    const isPast = date < today;
    const dayBookings = roomBookings.filter(
      (booking) => booking.startDate <= date && booking.endDate >= date,
    );
    const isOccupied = dayBookings.length > 0;
    const status = isPast ? "past" : isOccupied ? "occupied" : "free";
    const statusLabel = { past: "Passata", occupied: "Occupata", free: "Libera" }[status];
    const bookingCountLabel = dayBookings.length === 1
      ? "1 prenotazione"
      : `${dayBookings.length} prenotazioni`;
    const details = dayBookings.map((booking) => {
      const time = formatOccupiedTime(booking, date);
      const alignment = (firstDayOffset + day - 1) % 7 >= 5 ? " align-right" : "";
      return `<details class="availability-booking-details${alignment}">
        <summary aria-label="${escapeHtml(`${time}, mostra i dettagli della prenotazione`)}">${escapeHtml(time)} <span class="availability-details-label">Dettagli</span></summary>
        <dl class="availability-booking-info">
          <div><dt>Orario</dt><dd>${escapeHtml(time)}</dd></div>
          <div><dt>Referente</dt><dd>${escapeHtml(booking.contactPerson)}</dd></div>
          <div><dt>Utente</dt><dd>${escapeHtml(booking.userName)}</dd></div>
          <div><dt>Gruppo</dt><dd>${escapeHtml(booking.groupName)}</dd></div>
          ${booking.eventDescription ? `<div><dt>Descrizione</dt><dd>${escapeHtml(booking.eventDescription)}</dd></div>` : ""}
        </dl>
      </details>`;
    }).join("");
    const dateLabel = new Intl.DateTimeFormat("it-IT", {
      weekday: "long", day: "numeric", month: "long", year: "numeric",
    }).format(new Date(year, monthIndex, day, 12));
    const holiday = holidays.get(date);
    cells.push(
      `<div class="availability-day ${status}" role="gridcell" aria-label="${escapeHtml(`${dateLabel}${holiday ? `, ${holiday}` : ""}, ${statusLabel.toLocaleLowerCase("it")}${isOccupied ? `, ${bookingCountLabel}` : ""}`)}">
        <div class="availability-day-date">
          <span class="availability-day-number">${day}</span>
          ${holiday ? `<span class="availability-holiday" title="${escapeHtml(holiday)}">${escapeHtml(holiday)}</span>` : ""}
        </div>
        <span class="availability-day-status">${statusLabel}</span>
        ${details}
      </div>`,
    );
  }
  daysElement.innerHTML = cells.join("");
}

function renderManagerAccess() {
  const isManager = Boolean(state.managerToken);
  $("#manager-open").classList.toggle("hidden", isManager);
  $("#manager-logout").classList.toggle("hidden", !isManager);
  $("#manager-panel").classList.toggle("hidden", !isManager);
}

function renderManagerBookings() {
  const body = $("#manager-bookings");
  const query = $("#manager-room-filter").value.trim().toLocaleLowerCase("it");
  const selectedDate = $("#manager-date-filter").value;
  const bookings = state.bookings.filter((booking) => {
    const matchesRoom = booking.roomName.toLocaleLowerCase("it").includes(query);
    const matchesDate = !selectedDate
      || (booking.startDate <= selectedDate && booking.endDate >= selectedDate);
    return matchesRoom && matchesDate;
  });
  if (!bookings.length) {
    const message = state.bookings.length
      ? "Nessuna prenotazione corrisponde ai filtri."
      : "Non ci sono ancora prenotazioni.";
    body.innerHTML = `<tr><td class="table-empty" colspan="8">${message}</td></tr>`;
    return;
  }
  body.innerHTML = bookings.map((booking) =>
    `<tr>
      <td><span class="room-name">${escapeHtml(booking.roomName)}</span></td>
      <td>${escapeHtml(formatPeriod(booking))}</td>
      <td>${escapeHtml(booking.startTime)} – ${escapeHtml(booking.endTime)}</td>
      <td>${escapeHtml(booking.groupName)}</td>
      <td>${escapeHtml(booking.eventDescription || "")}</td>
      <td>${escapeHtml(booking.userName)}</td>
      <td>${escapeHtml(booking.contactPerson)}</td>
      <td class="manager-actions">
        <button class="table-action table-action-danger" type="button" data-delete-id="${escapeHtml(booking.id)}">Annulla</button>
      </td>
    </tr>`,
  ).join("");
}

async function loadCalendar() {
  try {
    const result = await request("/api/calendar");
    state.calendar = result.bookings;
    state.calendarError = "";
    renderLastBookingUpdated(result.lastUpdated);
    renderCalendar();
  } catch (error) {
    state.calendar = [];
    state.calendarError = error.message;
    $("#last-booking-updated").textContent = "Non disponibile";
    $("#calendar-bookings").innerHTML =
      `<tr><td class="table-empty" colspan="10">${escapeHtml(error.message)}</td></tr>`;
    renderAvailabilityCalendar();
  }
}

async function loadManagerBookings() {
  if (!state.managerToken) return;
  try {
    const result = await request("/api/bookings");
    state.bookings = result.bookings;
    renderManagerBookings();
  } catch (error) {
    showToast(error.message, true);
  }
}

function setBookingDateDefaults(form) {
  const today = localDateValue(new Date());
  const start = form.elements.startDate;
  const end = form.elements.endDate;
  start.min = today;
  end.min = today;
  if (!start.value) start.value = today;
  if (!end.value) end.value = start.value;
}

function updateEndDateMin(form) {
  const start = form.elements.startDate;
  const end = form.elements.endDate;
  end.min = start.value;
  if (end.value && end.value < start.value) end.value = start.value;
}

function updateRepeatControls() {
  const form = $("#booking-form");
  const repeats = Boolean(form.elements.repeatWeekday.value);
  const untilField = $("#repeat-until-field");
  const untilInput = form.elements.repeatUntil;
  untilField.classList.toggle("hidden", !repeats);
  untilInput.disabled = !repeats;
  untilInput.required = repeats;
  $("#repeat-help").classList.toggle("hidden", !repeats);
  if (repeats) {
    const startDate = new Date(`${form.elements.startDate.value}T12:00:00`);
    const startWeekday = (startDate.getDay() + 6) % 7;
    const offset = (Number(form.elements.repeatWeekday.value) - startWeekday + 7) % 7;
    startDate.setDate(startDate.getDate() + offset);
    untilInput.min = localDateValue(startDate);
    if (untilInput.value && untilInput.value < untilInput.min) untilInput.value = "";
  }
}

function renderConfig() {
  $("#room").innerHTML = roomOptions();
  $("#edit-form").elements.roomId.innerHTML = roomOptions();
  $("#availability-room").innerHTML = roomOptions(state.rooms.length ? state.rooms[0].id : "");
  setBookingDateDefaults($("#booking-form"));
  setBookingDateDefaults($("#edit-form"));
  updateRepeatControls();
  renderDirectory();
}

function validateBookingRange(form, errorElement) {
  const values = new FormData(form);
  const start = new Date(`${values.get("startDate")}T${values.get("startTime")}`);
  const end = new Date(`${values.get("endDate")}T${values.get("endTime")}`);
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime()) || end <= start) {
    errorElement.textContent = "La data e l'orario di fine devono essere successivi all'inizio.";
    return false;
  }
  return true;
}

async function openEditDialog(bookingId) {
  const booking = state.bookings.find((item) => item.id === bookingId)
    || state.calendar.find((item) => item.id === bookingId);
  if (!booking) return;
  const form = $("#edit-form");
  form.elements.bookingId.value = booking.id;
  form.elements.roomId.innerHTML = roomOptions(booking.roomId);
  form.elements.groupName.innerHTML = groupOptions(booking.groupName);
  form.elements.userName.innerHTML =
    directoryOptions(state.users, "Seleziona l'utenza", booking.userName);
  form.elements.contactPerson.innerHTML =
    directoryOptions(state.contacts, "Seleziona il referente", booking.contactPerson);
  form.elements.startDate.value = booking.startDate;
  form.elements.endDate.value = booking.endDate;
  form.elements.startTime.value = booking.startTime;
  form.elements.endTime.value = booking.endTime;
  form.elements.eventDescription.value = booking.eventDescription || "";
  form.elements.userName.value = booking.userName;
  form.elements.contactPerson.value = booking.contactPerson;
  form.elements.startDate.min = booking.startDate;
  form.elements.endDate.min = booking.startDate;
  $("#edit-error").textContent = "";
  updateEndDateMin(form);
  $("#edit-dialog").showModal();
}

$("#booking-form").elements.startDate.addEventListener("change", () => {
  updateEndDateMin($("#booking-form"));
  updateRepeatControls();
});
$("#edit-form").elements.startDate.addEventListener("change", () =>
  updateEndDateMin($("#edit-form")),
);
$("#calendar-room-filter").addEventListener("input", renderCalendar);
$("#calendar-date-filter").addEventListener("change", renderCalendar);
$("#calendar thead").addEventListener("click", (event) => {
  const button = event.target.closest("[data-sort]");
  if (!button) return;
  if (state.calendarSort.key === button.dataset.sort) {
    state.calendarSort.direction = state.calendarSort.direction === "asc" ? "desc" : "asc";
  } else {
    state.calendarSort = {
      key: button.dataset.sort,
      direction: "asc",
    };
  }
  renderCalendar();
});
$("#manager-room-filter").addEventListener("input", renderManagerBookings);
$("#manager-date-filter").addEventListener("change", renderManagerBookings);
$("#availability-room").addEventListener("change", renderAvailabilityCalendar);
$("#availability-previous").addEventListener("click", () => {
  state.availabilityMonth = new Date(
    state.availabilityMonth.getFullYear(),
    state.availabilityMonth.getMonth() - 1,
    1,
  );
  renderAvailabilityCalendar();
});
$("#availability-next").addEventListener("click", () => {
  state.availabilityMonth = new Date(
    state.availabilityMonth.getFullYear(),
    state.availabilityMonth.getMonth() + 1,
    1,
  );
  renderAvailabilityCalendar();
});
$("#repeat-weekday").addEventListener("change", updateRepeatControls);
$("#clear-calendar-filters").addEventListener("click", () => {
  $("#calendar-room-filter").value = "";
  $("#calendar-date-filter").value = "";
  renderCalendar();
});
$("#clear-manager-filters").addEventListener("click", () => {
  $("#manager-room-filter").value = "";
  $("#manager-date-filter").value = "";
  renderManagerBookings();
});

$("#booking-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const errorElement = $("#form-error");
  const submitButton = $("#submit-booking");
  errorElement.textContent = "";
  if (!validateBookingRange(form, errorElement)) return;
  const values = Object.fromEntries(new FormData(form).entries());
  submitButton.disabled = true;
  submitButton.textContent = "Invio in corso…";
  try {
    const booking = await request("/api/bookings", {
      method: "POST",
      body: JSON.stringify(values),
    });
    if (values.repeatWeekday) {
      const weekday = form.elements.repeatWeekday.selectedOptions[0].textContent.toLocaleLowerCase("it");
      const occurrenceLabel = booking.bookingCount === 1
        ? "1 appuntamento"
        : `${booking.bookingCount} appuntamenti`;
      $("#confirmation-details").textContent =
        `${occurrenceLabel}, ${weekday}, dal ${formatDate(booking.firstDate)} al ${formatDate(booking.lastDate)} · ${booking.startTime}–${booking.endTime}`;
    } else {
      $("#confirmation-details").textContent =
        `${booking.roomName} · ${formatPeriod(booking)} · ${booking.startTime}–${booking.endTime}`;
    }
    $("#confirmation-code").textContent = booking.confirmationCode;
    $("#confirmation-dialog").showModal();
    const roomId = values.roomId;
    const groupName = values.groupName;
    form.reset();
    form.elements.roomId.value = roomId;
    form.elements.groupName.value = groupName;
    setBookingDateDefaults(form);
    updateRepeatControls();
    await Promise.all([loadCalendar(), loadManagerBookings()]);
  } catch (error) {
    errorElement.textContent = error.message;
  } finally {
    submitButton.disabled = false;
    submitButton.innerHTML = 'Invia prenotazione <span aria-hidden="true">→</span>';
  }
});

function connectDirectoryForm(formId, endpoint, errorId, successMessage) {
  $(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    $(`#${errorId}`).textContent = "";
    try {
      const result = await request(endpoint, {
        method: "POST",
        body: JSON.stringify({ name: new FormData(form).get("name") }),
      });
      state.groups = result.groups;
      state.users = result.users;
      state.contacts = result.contacts;
      renderDirectory();
      form.reset();
      showToast(successMessage);
    } catch (error) {
      $(`#${errorId}`).textContent = error.message;
    }
  });
}

connectDirectoryForm("#group-form", "/api/groups", "group-error", "Gruppo aggiunto all'elenco.");
connectDirectoryForm("#user-form", "/api/users", "user-error", "Utente aggiunto all'elenco.");
connectDirectoryForm("#contact-form", "/api/contacts", "contact-error", "Referente aggiunto all'elenco.");

$("#manager-directory").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-directory-remove]");
  if (!button) return;
  const collection = button.dataset.directoryRemove;
  const name = button.dataset.directoryName;
  const labels = { groups: "gruppo", users: "utente", contacts: "referente" };
  if (!window.confirm(
    `Rimuovere ${labels[collection]} "${name}" dall'elenco? Le prenotazioni già inserite manterranno i dati registrati.`,
  )) return;
  try {
    const result = await request(`/api/${collection}`, {
      method: "DELETE",
      body: JSON.stringify({ name }),
    });
    state.groups = result.groups;
    state.users = result.users;
    state.contacts = result.contacts;
    renderDirectory();
    showToast(`${labels[collection][0].toUpperCase()}${labels[collection].slice(1)} rimosso dall'elenco.`);
  } catch (error) {
    showToast(error.message, true);
  }
});

$("#manager-bookings").addEventListener("click", async (event) => {
  const deleteButton = event.target.closest("[data-delete-id]");
  if (!deleteButton || !window.confirm("Vuoi annullare questa prenotazione?")) return;
  try {
    await request(`/api/bookings/${encodeURIComponent(deleteButton.dataset.deleteId)}`, {
      method: "DELETE",
    });
    await Promise.all([loadManagerBookings(), loadCalendar()]);
    showToast("Prenotazione annullata.");
  } catch (error) {
    showToast(error.message, true);
  }
});

$("#calendar-bookings").addEventListener("click", (event) => {
  const editButton = event.target.closest("[data-edit-id]");
  if (editButton) openEditDialog(editButton.dataset.editId);
});

$("#edit-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  if (!validateBookingRange(form, $("#edit-error"))) return;
  const values = Object.fromEntries(new FormData(form).entries());
  const bookingId = values.bookingId;
  delete values.bookingId;
  $("#edit-error").textContent = "";
  $("#save-edit").disabled = true;
  try {
    await request(`/api/bookings/${encodeURIComponent(bookingId)}`, {
      method: "PUT",
      body: JSON.stringify(values),
    });
    $("#edit-dialog").close();
    await Promise.all([loadManagerBookings(), loadCalendar()]);
    showToast("Prenotazione aggiornata.");
  } catch (error) {
    $("#edit-error").textContent = error.message;
  } finally {
    $("#save-edit").disabled = false;
  }
});

$("#manager-open").addEventListener("click", () => $("#login-dialog").showModal());
$("#manager-logout").addEventListener("click", async () => {
  try {
    await request("/api/logout", { method: "POST", body: "{}" });
  } catch (error) {
    showToast(error.message, true);
  } finally {
    state.managerToken = "";
    sessionStorage.removeItem("managerToken");
    state.bookings = [];
    renderManagerAccess();
  }
});
$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  $("#login-error").textContent = "";
  try {
    const result = await request("/api/login", {
      method: "POST",
      body: JSON.stringify({ password: new FormData(form).get("password") }),
    });
    state.managerToken = result.token;
    sessionStorage.setItem("managerToken", state.managerToken);
    form.reset();
    $("#login-dialog").close();
    renderManagerAccess();
    await loadManagerBookings();
    $("#manager-panel").scrollIntoView({ behavior: "smooth" });
  } catch (error) {
    $("#login-error").textContent = error.message;
  }
});

document.querySelectorAll("[data-close-dialog]").forEach((button) => {
  button.addEventListener("click", () => $(`#${button.dataset.closeDialog}`).close());
});
$("#confirmation-close").addEventListener("click", () => $("#confirmation-dialog").close());
$("#confirmation-dialog").addEventListener("click", (event) => {
  if (event.target === $("#confirmation-dialog")) $("#confirmation-dialog").close();
});

Promise.all([request("/api/config"), request("/api/directory")])
  .then(([config, directory]) => {
    state.rooms = config.rooms;
    state.groups = directory.groups;
    state.users = directory.users;
    state.contacts = directory.contacts;
    renderConfig();
    renderManagerAccess();
    return Promise.all([loadCalendar(), loadManagerBookings()]);
  })
  .catch((error) => showToast(error.message, true));
