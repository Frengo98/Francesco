const state = { data: { players: [], matches: [], historicalMatchCount: 0, booking: null, lastUpdated: null }, token: sessionStorage.getItem("adminToken") || "" };
const $ = (selector) => document.querySelector(selector);
const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
const maxPlayerPhotoBytes = 2 * 1024 * 1024;
const historicalFields = [
  ["appearances", "Presenze"], ["goals", "Gol"], ["assists", "Assist"], ["ownGoals", "Autogol"],
  ["mvp", "MVP"], ["wins", "Vittorie"], ["losses", "Sconfitte"], ["draws", "Pareggi"],
];
let toastTimer;
let entryPlayerSignature = null;
let historicalSignature = null;
let editingMatchId = null;
let activePlayerId = null;
let photoLightboxSourceRect = null;
let photoLightboxAnimations = [];
let photoLightboxClosing = false;
const playerSort = { key: "totalScore", direction: "desc" };
const latestMatchSort = { key: "totalScore", direction: "desc" };

function readPlayerPhoto(file) {
  if (file.size > maxPlayerPhotoBytes) {
    return Promise.reject(new Error("La foto non può superare 2 MB."));
  }
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
    return Promise.reject(new Error("Scegli una foto JPG, PNG o WebP."));
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result !== "string") {
        reject(new Error("Impossibile leggere il file della foto."));
        return;
      }
      const image = new Image();
      image.onload = () => {
        const scale = Math.min(1, 512 / Math.max(image.naturalWidth, image.naturalHeight));
        const width = Math.max(1, Math.round(image.naturalWidth * scale));
        const height = Math.max(1, Math.round(image.naturalHeight * scale));
        const canvas = document.createElement("canvas");
        canvas.width = width;
        canvas.height = height;
        const context = canvas.getContext("2d");
        if (!context) {
          reject(new Error("Impossibile convertire la foto."));
          return;
        }
        context.fillStyle = "#fff";
        context.fillRect(0, 0, width, height);
        context.drawImage(image, 0, 0, width, height);
        const jpegData = canvas.toDataURL("image/jpeg", 0.86);
        if (!jpegData.startsWith("data:image/jpeg;base64,")
          || Math.ceil(jpegData.split(",")[1].length * 3 / 4) > maxPlayerPhotoBytes) {
          reject(new Error("La foto convertita supera 2 MB."));
          return;
        }
        resolve(jpegData);
      };
      image.onerror = () => reject(new Error("Il file selezionato non è un'immagine valida."));
      image.src = reader.result;
    };
    reader.onerror = () => reject(new Error("Impossibile leggere il file della foto."));
    reader.readAsDataURL(file);
  });
}

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) headers["X-Admin-Token"] = state.token;
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...options, headers });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/login") {
      state.token = "";
      sessionStorage.removeItem("adminToken");
      resetMatchForm();
      renderAccess();
      if (activePlayerId) renderPlayerProfile(activePlayerId);
      renderMatches();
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
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 3200);
}

function renderAccess() {
  const isAdmin = Boolean(state.token);
  $("#access-label").textContent = isAdmin ? "Modalità amministratore" : "Sola visualizzazione";
  $("#login-open").classList.toggle("hidden", isAdmin);
  $("#logout").classList.toggle("hidden", !isAdmin);
  $("#management").classList.toggle("hidden", !isAdmin);
  renderBooking();
}

function formatDate(value, options = { day: "2-digit", month: "short", year: "numeric" }) {
  if (!value) return "";
  const date = new Date(`${value.slice(0, 10)}T12:00:00`);
  return new Intl.DateTimeFormat("it-IT", options).format(date);
}

function formatReservationDateTime(value) {
  const date = value ? new Date(value) : null;
  if (!date || Number.isNaN(date.getTime())) return "Data non disponibile";
  return new Intl.DateTimeFormat("it-IT", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function renderUpdatedAt() {
  $("#last-updated").textContent = state.data.lastUpdated
    ? new Intl.DateTimeFormat("it-IT", { dateStyle: "medium", timeStyle: "short" }).format(new Date(state.data.lastUpdated))
    : "Nessun aggiornamento";
}

function sortRankingItems(items, sort) {
  const nameOf = (item) => item.name || `${item.firstName} ${item.lastName}`;
  return [...items].sort((first, second) => {
    const firstName = nameOf(first);
    const secondName = nameOf(second);
    const comparison = sort.key === "name"
      ? firstName.localeCompare(secondName, "it")
      : sort.key === "role"
        ? String(first.role || "").localeCompare(String(second.role || ""), "it", { sensitivity: "base" })
        : Number((sort.key === "position" ? first.position : first.statistics[sort.key]) || 0)
          - Number((sort.key === "position" ? second.position : second.statistics[sort.key]) || 0);
    const direction = sort.direction === "asc" ? 1 : -1;
    return comparison * direction || firstName.localeCompare(secondName, "it");
  });
}

function updateSortIndicators(table, sort) {
  table.querySelectorAll("th[data-sort]").forEach((heading) => {
    const button = heading.querySelector("[data-sort]");
    const active = button.dataset.sort === sort.key;
    heading.setAttribute("aria-sort", active ? (sort.direction === "asc" ? "ascending" : "descending") : "none");
    button.querySelector(".sort-indicator").textContent = active
      ? (sort.direction === "asc" ? " ↑" : " ↓")
      : " ↕";
  });
}

function toggleSort(sort, key) {
  if (sort.key === key) {
    sort.direction = sort.direction === "asc" ? "desc" : "asc";
  } else {
    sort.key = key;
    sort.direction = key === "name" || key === "role" ? "asc" : "desc";
  }
}

function renderSummary() {
  const players = state.data.players;
  const matches = state.data.matches;
  const historicalMatchCount = state.data.historicalMatchCount || 0;
  $("#match-count").textContent = historicalMatchCount + matches.length;
  $("#player-count").textContent = players.length;
  $("#goal-count").textContent = players.reduce((total, player) => total + Number(player.statistics.goals), 0);
  $("#assist-count").textContent = players.reduce((total, player) => total + Number(player.statistics.assists), 0);
  $("#match-caption").textContent = historicalMatchCount
    ? `${historicalMatchCount} pregresse · ${matches.length} registrate`
    : `${matches.length} ${matches.length === 1 ? "partita" : "partite"}`;
  renderUpdatedAt();
}

function renderPlayers() {
  const query = $("#player-search").value.trim().toLocaleLowerCase("it");
  const scoreOrder = [...state.data.players].sort(
    (first, second) => Number(second.statistics.totalScore) - Number(first.statistics.totalScore),
  );
  const positions = new Map();
  let previousScore = null;
  let currentPosition = 0;
  scoreOrder.forEach((player, index) => {
    const score = Number(player.statistics.totalScore);
    if (score !== previousScore) currentPosition = index + 1;
    positions.set(player.id, currentPosition);
    previousScore = score;
  });
  const players = sortRankingItems(
    state.data.players
      .filter((player) => `${player.firstName} ${player.lastName}`.toLocaleLowerCase("it").includes(query))
      .map((player) => ({ ...player, position: positions.get(player.id) })),
    playerSort,
  );
  updateSortIndicators($("#players-ranking"), playerSort);
  const table = $("#players-table");
  if (!players.length) {
    table.innerHTML = `<tr><td class="table-empty" colspan="13">${state.data.players.length ? "Nessun giocatore corrisponde alla ricerca." : "Nessun giocatore inserito."}</td></tr>`;
    return;
  }
  table.innerHTML = players.map((player) => {
    const stats = player.statistics;
    const initials = `${player.firstName[0] || ""}${player.lastName[0] || ""}`.toUpperCase();
    const rankClass = player.position <= 3 ? ` rank-${player.position}` : "";
    const avatar = player.photoUrl
      ? `<img class="player-avatar" src="${escapeHtml(player.photoUrl)}" alt="" loading="lazy">`
      : `<span class="player-avatar" aria-hidden="true">${escapeHtml(initials)}</span>`;
    return `<tr>
      <td><span class="rank-badge${rankClass}" aria-label="Posizione ${player.position}">${player.position}°</span></td>
      <td><button class="player-link" type="button" data-player-id="${escapeHtml(player.id)}">${avatar}${escapeHtml(player.firstName)} ${escapeHtml(player.lastName)}</button></td>
      <td>${escapeHtml(player.role || "—")}</td>
      <td>${stats.appearances}</td><td>${stats.goals}</td><td>${stats.assists}</td><td>${stats.ownGoals}</td><td>${stats.mvp}</td>
      <td>${stats.wins}</td><td>${stats.losses}</td><td>${stats.draws}</td><td>${stats.totalScore}</td><td>›</td>
    </tr>`;
  }).join("");
}

function renderEntryList() {
  const signature = state.data.players.map((player) => player.id).join(",");
  if (signature === entryPlayerSignature) return;
  entryPlayerSignature = signature;
  const list = $("#entry-list");
  if (!state.data.players.length) {
    list.innerHTML = '<p class="empty-note">Aggiungi prima i giocatori alla rosa.</p>';
    return;
  }
  const players = sortPlayersAlphabetically(state.data.players);
  list.innerHTML = `<div class="entry-labels"><span>Giocatore</span><span>Squadra</span><span>Gol</span><span>Ass.</span><span>Aut.</span><span>MVP</span></div>` +
    players.map((player) => `<div class="entry-row" data-player-id="${escapeHtml(player.id)}">
      <label class="entry-player"><input class="entry-selected" type="checkbox"><span>${escapeHtml(player.firstName)} ${escapeHtml(player.lastName)}</span></label>
      <select class="entry-team" aria-label="Squadra di ${escapeHtml(player.firstName)} ${escapeHtml(player.lastName)}"><option value="A">Squadra A</option><option value="B">Squadra B</option></select>
      <input class="entry-goals" type="number" min="0" value="0" aria-label="Gol">
      <input class="entry-assists" type="number" min="0" value="0" aria-label="Assist">
      <input class="entry-own-goals" type="number" min="0" value="0" aria-label="Autogol">
      <label class="mvp-cell"><input class="entry-mvp" type="radio" name="match-mvp" aria-label="MVP">★</label>
    </div>`).join("");
}

function renderHistoricalEditor() {
  const signature = JSON.stringify({
    matchCount: state.data.historicalMatchCount || 0,
    players: state.data.players.map((player) => ({
      id: player.id,
      firstName: player.firstName,
      lastName: player.lastName,
      historicalStatistics: player.historicalStatistics,
    })),
  });
  if (signature === historicalSignature) return;
  historicalSignature = signature;

  $("#historical-form").elements.matchCount.value = state.data.historicalMatchCount || 0;
  const list = $("#historical-list");
  if (!state.data.players.length) {
    list.innerHTML = '<p class="empty-note">Aggiungi prima i giocatori alla rosa.</p>';
    return;
  }
  list.innerHTML = `<table class="historical-table">
    <thead><tr><th>Giocatore</th>${historicalFields.map(([, label]) => `<th>${label}</th>`).join("")}</tr></thead>
    <tbody>${state.data.players.map((player) => `<tr data-player-id="${escapeHtml(player.id)}">
      <td>${escapeHtml(player.firstName)} ${escapeHtml(player.lastName)}</td>
      ${historicalFields.map(([field, label]) => `<td><input type="number" min="0" step="1" required value="${Number(player.historicalStatistics && player.historicalStatistics[field]) || 0}" data-stat="${field}" aria-label="${label} di ${escapeHtml(player.firstName)} ${escapeHtml(player.lastName)}"></td>`).join("")}
    </tr>`).join("")}</tbody>
  </table>`;
}

function renderMatches() {
  const matches = [...state.data.matches].sort((a, b) => b.date.localeCompare(a.date));
  const container = $("#matches-list");
  if (!matches.length) {
    const message = state.data.historicalMatchCount
      ? `Le ${state.data.historicalMatchCount} partite pregresse sono incluse nei totali, senza dettaglio per singola gara.`
      : "Le partite registrate appariranno qui.";
    container.innerHTML = `<div class="empty-state"><span>◷</span><p>${message}</p></div>`;
    return;
  }
  container.innerHTML = matches.map((match) => {
    const teams = ["A", "B"].map((team) => {
      const entries = match.entries.filter((entry) => entry.team === team);
      const players = entries.length
        ? entries.map((entry) => `<li class="match-player">
            <span class="match-player-name">${escapeHtml(entry.playerName)}${entry.mvp ? ' <span class="mvp-tag">★ MVP</span>' : ""}</span>
            <span class="match-player-stats">Gol ${entry.goals} · Assist ${entry.assists} · Autogol ${entry.ownGoals}</span>
          </li>`).join("")
        : '<li class="match-team-empty">Nessun giocatore</li>';
      return `<section class="match-team">
        <h3>Squadra ${team}</h3>
        <ul class="match-player-list">${players}</ul>
      </section>`;
    }).join("");
    const editButton = state.token
      ? `<button class="button button-quiet edit-match" type="button" data-edit-match-id="${escapeHtml(match.id)}">Modifica partita</button>`
      : "";
    return `<article class="match-card">
      <div class="match-card-top"><span>${escapeHtml(formatDate(match.date))}</span><span>${match.entries.length} ${match.entries.length === 1 ? "presenza" : "presenze"}</span></div>
      <div class="match-score">${match.scoreA}<span>Squadra A&nbsp; — &nbsp;Squadra B</span>${match.scoreB}</div>
      <div class="match-teams">${teams}</div>
      ${editButton}
    </article>`;
  }).join("");
}

function bookingTokenKey(bookingId, playerId) {
  return `bookingReservation:${bookingId}:${playerId}`;
}

function sortPlayersAlphabetically(players) {
  return [...players].sort((first, second) =>
    `${first.firstName} ${first.lastName}`.localeCompare(`${second.firstName} ${second.lastName}`, "it", { sensitivity: "base" }),
  );
}

function renderBooking() {
  const booking = state.data.booking;
  const isAdmin = Boolean(state.token);
  const adminControls = $("#booking-admin-controls");
  const startForm = $("#booking-start-form");
  const adminActions = $("#booking-admin-active");
  const bookingStatus = $("#booking-status");
  adminControls.classList.toggle("hidden", !isAdmin);
  startForm.classList.toggle("hidden", !isAdmin || Boolean(booking && booking.isOpen));
  adminActions.classList.toggle("hidden", !isAdmin || !booking);

  if (!booking) {
    bookingStatus.textContent = "Nessuna prenotazione aperta";
    bookingStatus.classList.remove("booking-status-open", "booking-status-closed");
    bookingStatus.classList.add("booking-status-empty");
    $("#booking-summary").innerHTML = '<span class="booking-chip">L’amministratore non ha ancora aperto le prenotazioni.</span>';
    $("#booking-rosters").innerHTML = "";
    $("#booking-history").classList.add("hidden");
    $("#booking-history-list").innerHTML = "";
    $("#booking-reserve-form").classList.add("hidden");
    return;
  }

  bookingStatus.textContent = `${booking.isOpen ? "Prenotazioni aperte" : "Prenotazioni chiuse"} · ${formatDate(booking.date)}`;
  bookingStatus.classList.remove("booking-status-empty");
  bookingStatus.classList.toggle("booking-status-open", booking.isOpen);
  bookingStatus.classList.toggle("booking-status-closed", !booking.isOpen);
  $("#toggle-booking").textContent = booking.isOpen ? "Chiudi prenotazioni" : "Riapri prenotazioni";
  $("#booking-summary").innerHTML = [
    ["Posti disponibili", booking.availableSpots],
    ["Confermati", booking.reservations.filter((reservation) => reservation.status === "confirmed").length],
    ["In coda", booking.waitingCount],
  ].map(([label, value]) => `<span class="booking-chip">${label} <strong>${value}</strong></span>`).join("");

  const reservedPlayerIds = new Set(booking.reservations.map((reservation) => reservation.playerId));
  const availablePlayers = sortPlayersAlphabetically(
    state.data.players.filter((player) => !reservedPlayerIds.has(player.id)),
  );
  const reserveForm = $("#booking-reserve-form");
  reserveForm.classList.toggle("hidden", !booking.isOpen || !availablePlayers.length);
  if (booking.isOpen && availablePlayers.length) {
    $("#booking-player").innerHTML = `<option value="">Seleziona giocatore</option>${availablePlayers
      .map((player) => `<option value="${escapeHtml(player.id)}">${escapeHtml(player.firstName)} ${escapeHtml(player.lastName)}</option>`)
      .join("")}`;
    $("#booking-submit").textContent = booking.availableSpots ? "Prenota posto" : "Entra in coda";
  }

  const renderReservation = (reservation) => {
    const cancelToken = localStorage.getItem(bookingTokenKey(booking.id, reservation.playerId));
    const canCancel = isAdmin || cancelToken;
    const queueLabel = reservation.status === "waiting"
      ? `<span>Coda ${reservation.queuePosition}</span>`
      : "<span>Confermato</span>";
    const removeLabel = isAdmin ? "Elimina" : "Annulla";
    const removeClass = isAdmin ? "button button-danger" : "button button-quiet";
    const cancelButton = canCancel
      ? `<button class="${removeClass}" type="button" data-cancel-reservation="${escapeHtml(reservation.playerId)}" aria-label="${removeLabel} la prenotazione di ${escapeHtml(reservation.playerName)}">${removeLabel}</button>`
      : "";
    return `<li class="booking-row">
      <span class="booking-row-details">
        <span class="booking-row-name">${escapeHtml(reservation.playerName)}</span>
        <small class="booking-row-created">Inserito il ${escapeHtml(formatReservationDateTime(reservation.createdAt))}</small>
      </span>
      <span class="booking-row-meta">${queueLabel}${cancelButton}</span>
    </li>`;
  };
  const confirmed = booking.reservations.filter((reservation) => reservation.status === "confirmed");
  const waiting = booking.reservations.filter((reservation) => reservation.status === "waiting");
  const confirmedRows = confirmed.length
    ? confirmed.map(renderReservation).join("")
    : '<li class="booking-empty">Nessun giocatore prenotato.</li>';
  const waitingRows = waiting.length
    ? waiting.map(renderReservation).join("")
    : '<li class="booking-empty">La coda è vuota.</li>';
  $("#booking-rosters").innerHTML = `
    <section class="booking-roster"><h3>Posti confermati <span>${confirmed.length}/${booking.capacity}</span></h3><ul class="booking-list">${confirmedRows}</ul></section>
    <section class="booking-roster"><h3>Coda <span>${waiting.length}</span></h3><ul class="booking-list">${waitingRows}</ul></section>`;
  $("#booking-history").classList.remove("hidden");
  $("#booking-history-list").innerHTML = booking.history && booking.history.length
    ? [...booking.history].reverse().map((event) => {
      const playerName = escapeHtml(event.playerName || "Giocatore");
      const description = event.action === "added"
        ? event.actor === "admin"
          ? `${playerName} è stato aggiunto dall'amministratore`
          : `${playerName} si è aggiunto`
        : event.action === "removed"
          ? event.actor === "admin"
            ? `${playerName} è stato rimosso dall'amministratore`
            : `${playerName} ha annullato la prenotazione`
          : `${playerName}: evento non riconosciuto`;
      return `<li class="booking-history-item">
        <span>${description}</span>
        <time datetime="${escapeHtml(event.createdAt || "")}">${escapeHtml(formatReservationDateTime(event.createdAt))}</time>
      </li>`;
    }).join("")
    : '<li class="booking-history-empty">Le aggiunte e le rimozioni appariranno qui.</li>';
}

function renderLatestMatch() {
  const latestMatch = state.data.matches.reduce(
    (latest, match) => !latest || match.date >= latest.date ? match : latest,
    null,
  );
  const caption = $("#latest-match-caption");
  const table = $("#latest-match-ranking");
  const body = $("#latest-match-players");
  updateSortIndicators(table, latestMatchSort);
  if (!latestMatch) {
    caption.textContent = "Nessuna partita registrata";
    const message = state.data.historicalMatchCount
      ? "I totali pregressi sono aggregati; registra una partita nel dettaglio per creare la mini classifica."
      : "Registra una partita per visualizzare la mini classifica.";
    body.innerHTML = `<tr><td class="table-empty" colspan="10">${message}</td></tr>`;
    return;
  }

  caption.textContent = `${formatDate(latestMatch.date)} · ${latestMatch.scoreA} – ${latestMatch.scoreB}`;
  const scoreA = Number(latestMatch.scoreA);
  const scoreB = Number(latestMatch.scoreB);
  const entries = latestMatch.entries.map((entry) => {
    const draw = scoreA === scoreB;
    const win = !draw && ((scoreA > scoreB && entry.team === "A") || (scoreB > scoreA && entry.team === "B"));
    const statistics = {
      appearances: 1,
      goals: Number(entry.goals),
      assists: Number(entry.assists),
      ownGoals: Number(entry.ownGoals),
      mvp: Number(Boolean(entry.mvp)),
      wins: Number(win),
      losses: Number(!draw && !win),
      draws: Number(draw),
    };
    statistics.totalScore = 3 * statistics.wins + 2 * statistics.mvp + statistics.draws;
    return { name: entry.playerName, statistics };
  });
  body.innerHTML = sortRankingItems(entries, latestMatchSort).map((entry) => {
    const stats = entry.statistics;
    return `<tr><td>${escapeHtml(entry.name)}</td><td>${stats.appearances}</td><td>${stats.goals}</td><td>${stats.assists}</td><td>${stats.ownGoals}</td><td>${stats.mvp}</td><td>${stats.wins}</td><td>${stats.losses}</td><td>${stats.draws}</td><td>${stats.totalScore}</td></tr>`;
  }).join("");
}

function animatePhotoLightbox(opening, image, lightbox, transform) {
  photoLightboxAnimations.forEach((animation) => animation.cancel());
  const duration = window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 260;
  const animations = [
    image.animate(
      opening
        ? [{ transform, opacity: 0.75 }, { transform: "translate(0, 0) scale(1)", opacity: 1 }]
        : [{ transform: "translate(0, 0) scale(1)", opacity: 1 }, { transform, opacity: 0.75 }],
      { duration, easing: "cubic-bezier(0.2, 0.75, 0.3, 1)" },
    ),
    lightbox.animate(
      opening ? [{ opacity: 0 }, { opacity: 1 }] : [{ opacity: 1 }, { opacity: 0 }],
      { duration, easing: "ease-out" },
    ),
  ];
  photoLightboxAnimations = animations;
  Promise.allSettled(animations.map((animation) => animation.finished)).then(() => {
    if (photoLightboxAnimations !== animations) return;
    animations.forEach((animation) => animation.cancel());
    photoLightboxAnimations = [];
    if (!opening && lightbox.open) lightbox.close();
  });
}

function openPhotoLightbox(button) {
  const lightbox = $("#photo-lightbox");
  const image = $("#photo-lightbox-image");
  photoLightboxClosing = false;
  const source = button.querySelector("img");
  const sourceRect = source.getBoundingClientRect();
  photoLightboxSourceRect = {
    x: sourceRect.left + sourceRect.width / 2,
    y: sourceRect.top + sourceRect.height / 2,
    width: sourceRect.width,
  };
  image.src = source.currentSrc || source.src;
  image.alt = button.dataset.photoAlt;
  lightbox.showModal();
  const targetRect = image.getBoundingClientRect();
  const scale = photoLightboxSourceRect.width / targetRect.width;
  const x = photoLightboxSourceRect.x - (targetRect.left + targetRect.width / 2);
  const y = photoLightboxSourceRect.y - (targetRect.top + targetRect.height / 2);
  animatePhotoLightbox(true, image, lightbox, `translate(${x}px, ${y}px) scale(${scale})`);
}

function closePhotoLightbox() {
  const lightbox = $("#photo-lightbox");
  if (!lightbox.open || !photoLightboxSourceRect || photoLightboxClosing) return;
  photoLightboxClosing = true;
  const image = $("#photo-lightbox-image");
  const imageRect = image.getBoundingClientRect();
  const scale = photoLightboxSourceRect.width / imageRect.width;
  const x = photoLightboxSourceRect.x - (imageRect.left + imageRect.width / 2);
  const y = photoLightboxSourceRect.y - (imageRect.top + imageRect.height / 2);
  animatePhotoLightbox(false, image, lightbox, `translate(${x}px, ${y}px) scale(${scale})`);
}

function showPlayerHistory(playerId) {
  activePlayerId = playerId;
  renderPlayerProfile(playerId, true);
}

function renderPlayerProfile(playerId, scroll = false) {
  const player = state.data.players.find((item) => item.id === playerId);
  if (!player) return;
  const playerName = `${player.firstName} ${player.lastName}`;
  $("#history-title").textContent = playerName;
  const initials = `${player.firstName[0] || ""}${player.lastName[0] || ""}`.toUpperCase();
  const profilePhoto = player.photoUrl
    ? `<button class="photo-expand-button" type="button" data-expand-photo data-photo-alt="Foto di ${escapeHtml(playerName)}" aria-label="Ingrandisci la foto di ${escapeHtml(playerName)}"><img class="player-profile-photo" src="${escapeHtml(player.photoUrl)}" alt=""></button>`
    : `<span class="player-profile-placeholder" aria-hidden="true">${escapeHtml(initials)}</span>`;
  const photoControl = state.token
    ? `<label class="player-photo-upload">Carica o cambia foto<input class="photo-file-input" type="file" accept="image/jpeg,image/png,image/webp" data-player-photo data-player-id="${escapeHtml(player.id)}"></label>`
    : "";
  const roleControl = state.token
    ? `<form class="player-role-form" data-player-role-form data-player-id="${escapeHtml(player.id)}"><label>Ruolo<input name="role" maxlength="3" value="${escapeHtml(player.role || "")}" placeholder="Rol"></label><button class="button button-primary" type="submit">Salva ruolo</button></form>`
    : `<span class="player-role">Ruolo <strong>${escapeHtml(player.role || "Non specificato")}</strong></span>`;
  $("#history-player-profile").innerHTML = `${profilePhoto}${photoControl}${roleControl}`;
  const stats = player.statistics;
  $("#history-summary").innerHTML = [
    ["Presenze", stats.appearances], ["Gol", stats.goals], ["Assist", stats.assists],
    ["Autogol", stats.ownGoals], ["MVP", stats.mvp], ["Vittorie", stats.wins],
    ["Sconfitte", stats.losses], ["Pareggi", stats.draws], ["Punteggio totale", stats.totalScore],
  ].map(([label, value]) => `<span class="history-chip">${label} <strong>${value}</strong></span>`).join("");
  const matches = state.data.matches.filter((match) => match.entries.some((entry) => entry.playerId === playerId)).sort((a, b) => b.date.localeCompare(a.date));
  $("#history-table").innerHTML = matches.length ? matches.map((match) => {
    const entry = match.entries.find((item) => item.playerId === playerId);
    return `<tr><td>${escapeHtml(formatDate(match.date))}</td><td>${match.scoreA} – ${match.scoreB}</td><td>Squadra ${escapeHtml(entry.team)}</td><td>${entry.goals}</td><td>${entry.assists}</td><td>${entry.ownGoals}</td><td>${entry.mvp ? '<span class="mvp-tag">★ MVP</span>' : "—"}</td></tr>`;
  }).join("") : `<tr><td class="table-empty" colspan="7">${state.data.historicalMatchCount ? "I totali pregressi sono aggregati e non hanno dettaglio partita per partita." : "Nessuna partita registrata."}</td></tr>`;
  $("#player-history").classList.remove("hidden");
  if (scroll) $("#player-history").scrollIntoView({ behavior: "smooth", block: "start" });
}

function render() {
  renderAccess();
  renderSummary();
  renderPlayers();
  renderLatestMatch();
  if (state.token) {
    renderEntryList();
    renderHistoricalEditor();
  }
  renderMatches();
}

function resetMatchForm() {
  const matchForm = $("#match-form");
  matchForm.reset();
  matchForm.elements.date.value = new Date().toISOString().slice(0, 10);
  matchForm.elements.scoreA.value = 0;
  matchForm.elements.scoreB.value = 0;
  $("#match-form-title").textContent = "Registra una partita";
  $("#match-form-description").textContent = "Risultato e statistiche individuali.";
  $("#save-match").textContent = "Salva partita";
  $("#cancel-match-edit").classList.add("hidden");
  editingMatchId = null;
}

function editMatch(matchId) {
  const match = state.data.matches.find((item) => item.id === matchId);
  if (!match) return;
  renderEntryList();
  const matchForm = $("#match-form");
  matchForm.elements.date.value = match.date;
  matchForm.elements.scoreA.value = match.scoreA;
  matchForm.elements.scoreB.value = match.scoreB;
  $("#entry-list").querySelectorAll(".entry-row").forEach((row) => {
    const entry = match.entries.find((item) => item.playerId === row.dataset.playerId);
    row.querySelector(".entry-selected").checked = Boolean(entry);
    row.querySelector(".entry-team").value = entry ? entry.team : "A";
    row.querySelector(".entry-goals").value = entry ? entry.goals : 0;
    row.querySelector(".entry-assists").value = entry ? entry.assists : 0;
    row.querySelector(".entry-own-goals").value = entry ? entry.ownGoals : 0;
    row.querySelector(".entry-mvp").checked = Boolean(entry && entry.mvp);
  });
  editingMatchId = match.id;
  $("#match-form-title").textContent = "Modifica partita";
  $("#match-form-description").textContent = "Correggi il risultato o le statistiche registrate.";
  $("#save-match").textContent = "Salva modifiche";
  $("#cancel-match-edit").classList.remove("hidden");
  matchForm.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function loadData() {
  state.data = await request("/api/data");
  render();
}

$("#login-open").addEventListener("click", () => $("#login-dialog").showModal());
$("#login-close").addEventListener("click", () => $("#login-dialog").close());
$("#logout").addEventListener("click", () => {
  state.token = "";
  sessionStorage.removeItem("adminToken");
  resetMatchForm();
  renderAccess();
  if (activePlayerId) renderPlayerProfile(activePlayerId);
  renderMatches();
  showToast("Sei uscito dalla modalità gestione.");
});
$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const loginForm = event.currentTarget;
  const form = new FormData(loginForm);
  $("#login-error").textContent = "";
  try {
    const result = await request("/api/login", { method: "POST", body: JSON.stringify({ password: form.get("password") }) });
    state.token = result.token;
    sessionStorage.setItem("adminToken", state.token);
    loginForm.reset();
    $("#login-dialog").close();
    renderAccess();
    activateDashboardTab($("#tab-home"));
    if (activePlayerId) renderPlayerProfile(activePlayerId);
    renderEntryList();
    renderHistoricalEditor();
    showToast("Accesso effettuato. Puoi aggiornare i dati.");
  } catch (error) {
    $("#login-error").textContent = error.message;
  }
});
$("#booking-start-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const bookingForm = event.currentTarget;
  const form = new FormData(bookingForm);
  if (state.data.booking && !window.confirm("Avviare una nuova prenotazione? La lista della prenotazione precedente verrà sostituita.")) {
    return;
  }
  try {
    state.data = await request("/api/booking", {
      method: "POST",
      body: JSON.stringify({ date: form.get("date"), capacity: form.get("capacity") }),
    });
    render();
    showToast("Prenotazioni aperte.");
  } catch (error) {
    showToast(error.message, true);
  }
});
$("#toggle-booking").addEventListener("click", async () => {
  const isOpen = state.data.booking && state.data.booking.isOpen;
  try {
    state.data = await request("/api/booking", {
      method: "PUT",
      body: JSON.stringify({ isOpen: !isOpen }),
    });
    render();
    showToast(isOpen ? "Prenotazioni chiuse." : "Prenotazioni riaperte.");
  } catch (error) {
    showToast(error.message, true);
  }
});
$("#load-booking-players").addEventListener("click", () => {
  if (editingMatchId) {
    showToast("Annulla o salva la modifica della partita prima di caricare le prenotazioni.", true);
    return;
  }
  const confirmedIds = new Set(
    (state.data.booking?.reservations || [])
      .filter((reservation) => reservation.status === "confirmed")
      .map((reservation) => reservation.playerId),
  );
  $("#entry-list").querySelectorAll(".entry-row").forEach((row) => {
    row.querySelector(".entry-selected").checked = confirmedIds.has(row.dataset.playerId);
  });
  activateDashboardTab($("#tab-home"));
  $("#match-form").scrollIntoView({ behavior: "smooth", block: "start" });
  showToast("Confermati caricati: puoi modificare i presenti prima di salvare.");
});
$("#booking-reserve-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const playerId = new FormData(event.currentTarget).get("playerId");
  try {
    const result = await request("/api/booking/reservations", {
      method: "POST",
      body: JSON.stringify({ playerId }),
    });
    localStorage.setItem(
      bookingTokenKey(result.data.booking.id, playerId),
      result.cancelToken,
    );
    state.data = result.data;
    render();
    showToast(
      state.data.booking.reservations.find((reservation) => reservation.playerId === playerId).status === "confirmed"
        ? "Prenotazione confermata."
        : "Aggiunto alla coda.",
    );
  } catch (error) {
    showToast(error.message, true);
  }
});
$("#booking-rosters").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-cancel-reservation]");
  if (!button) return;
  const playerId = button.dataset.cancelReservation;
  const booking = state.data.booking;
  const tokenKey = bookingTokenKey(booking.id, playerId);
  const reservationToken = localStorage.getItem(tokenKey) || "";
  try {
    state.data = await request(`/api/booking/reservations/${encodeURIComponent(playerId)}`, {
      method: "DELETE",
      headers: reservationToken ? { "X-Reservation-Token": reservationToken } : {},
    });
    localStorage.removeItem(tokenKey);
    render();
    showToast("Prenotazione rimossa. La coda è stata aggiornata.");
  } catch (error) {
    showToast(error.message, true);
  }
});
$("#player-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const playerForm = event.currentTarget;
  const form = new FormData(event.currentTarget);
  try {
    const photoFile = form.get("photo");
    const photo = photoFile && photoFile.size ? await readPlayerPhoto(photoFile) : "";
    state.data = await request("/api/players", { method: "POST", body: JSON.stringify({
      firstName: form.get("firstName"),
      lastName: form.get("lastName"),
      role: form.get("role"),
      photo,
    }) });
    playerForm.reset();
    render();
    showToast("Giocatore aggiunto alla rosa.");
  } catch (error) { showToast(error.message, true); }
});
$("#match-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const matchForm = event.currentTarget;
  const form = new FormData(matchForm);
  const entries = [...document.querySelectorAll(".entry-row")].filter((row) => row.querySelector(".entry-selected").checked).map((row) => ({
    playerId: row.dataset.playerId,
    team: row.querySelector(".entry-team").value,
    goals: row.querySelector(".entry-goals").value,
    assists: row.querySelector(".entry-assists").value,
    ownGoals: row.querySelector(".entry-own-goals").value,
    mvp: row.querySelector(".entry-mvp").checked,
  }));
  try {
    const path = editingMatchId ? `/api/matches/${encodeURIComponent(editingMatchId)}` : "/api/matches";
    state.data = await request(path, { method: editingMatchId ? "PUT" : "POST", body: JSON.stringify({
      date: form.get("date"), scoreA: form.get("scoreA"), scoreB: form.get("scoreB"), entries,
    }) });
    const wasEditing = Boolean(editingMatchId);
    resetMatchForm();
    render();
    showToast(wasEditing ? "Partita aggiornata e file Excel aggiornato." : "Partita registrata e file Excel aggiornato.");
  } catch (error) { showToast(error.message, true); }
});
$("#cancel-match-edit").addEventListener("click", () => {
  resetMatchForm();
  showToast("Modifica annullata.");
});
$("#historical-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const players = [...$("#historical-list").querySelectorAll("tbody tr[data-player-id]")].map((row) => ({
    playerId: row.dataset.playerId,
    ...Object.fromEntries(historicalFields.map(([field]) => [
      field,
      row.querySelector(`[data-stat="${field}"]`).value,
    ])),
  }));
  const inconsistentPlayer = players.find((player) => (
    Number(player.appearances) !== Number(player.wins) + Number(player.losses) + Number(player.draws)
  ));
  if (inconsistentPlayer) {
    const player = state.data.players.find((item) => item.id === inconsistentPlayer.playerId);
    showToast(
      `Le presenze di ${player.firstName} ${player.lastName} devono coincidere con vittorie, sconfitte e pareggi.`,
      true,
    );
    return;
  }
  try {
    state.data = await request("/api/historical", {
      method: "POST",
      body: JSON.stringify({ matchCount: form.get("matchCount"), players }),
    });
    render();
    showToast("Totali pregressi aggiornati.");
  } catch (error) { showToast(error.message, true); }
});
$("#players-ranking").addEventListener("click", (event) => {
  const button = event.target.closest("[data-sort]");
  if (!button) return;
  toggleSort(playerSort, button.dataset.sort);
  renderPlayers();
});
$("#latest-match-ranking").addEventListener("click", (event) => {
  const button = event.target.closest("[data-sort]");
  if (!button) return;
  toggleSort(latestMatchSort, button.dataset.sort);
  renderLatestMatch();
});
$("#players-table").addEventListener("click", (event) => {
  const button = event.target.closest("[data-player-id]");
  if (button) showPlayerHistory(button.dataset.playerId);
});
$("#player-history").addEventListener("change", async (event) => {
  const input = event.target.closest("[data-player-photo]");
  if (!input || !input.files || !input.files[0]) return;
  const playerId = input.dataset.playerId;
  try {
    const photo = await readPlayerPhoto(input.files[0]);
    state.data = await request(`/api/players/${encodeURIComponent(playerId)}/photo`, {
      method: "POST",
      body: JSON.stringify({ photo }),
    });
    render();
    showPlayerHistory(playerId);
    showToast("Foto del giocatore aggiornata.");
  } catch (error) {
    showToast(error.message, true);
  } finally {
    input.value = "";
  }
});
$("#player-history").addEventListener("submit", async (event) => {
  const form = event.target.closest("[data-player-role-form]");
  if (!form) return;
  event.preventDefault();
  const playerId = form.dataset.playerId;
  try {
    state.data = await request(`/api/players/${encodeURIComponent(playerId)}`, {
      method: "PUT",
      body: JSON.stringify({ role: new FormData(form).get("role") }),
    });
    render();
    showPlayerHistory(playerId);
    showToast("Ruolo del giocatore e file Excel aggiornati.");
  } catch (error) {
    showToast(error.message, true);
  }
});
$("#player-history").addEventListener("click", (event) => {
  const button = event.target.closest("[data-expand-photo]");
  if (!button) return;
  openPhotoLightbox(button);
});
$("#photo-lightbox-close").addEventListener("click", closePhotoLightbox);
$("#photo-lightbox").addEventListener("click", (event) => {
  if (event.target === event.currentTarget) closePhotoLightbox();
});
$("#photo-lightbox").addEventListener("cancel", (event) => {
  event.preventDefault();
  closePhotoLightbox();
});
$("#photo-lightbox").addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  event.preventDefault();
  closePhotoLightbox();
});
$("#photo-lightbox").addEventListener("close", () => {
  $("#photo-lightbox-image").removeAttribute("src");
  photoLightboxSourceRect = null;
  photoLightboxClosing = false;
});
$("#matches-list").addEventListener("click", (event) => {
  const button = event.target.closest("[data-edit-match-id]");
  if (button && state.token) {
    activateDashboardTab($("#tab-home"));
    editMatch(button.dataset.editMatchId);
  }
});
const dashboardTabs = Array.from($("#dashboard-tabs").querySelectorAll("[data-dashboard-tab]"));
function activateDashboardTab(selectedTab) {
  dashboardTabs.forEach((tab) => {
    const selected = tab === selectedTab;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    document.getElementById(tab.getAttribute("aria-controls")).classList.toggle("hidden", !selected);
  });
}
$("#dashboard-tabs").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-dashboard-tab]");
  if (tab) activateDashboardTab(tab);
});
$("#dashboard-tabs").addEventListener("keydown", (event) => {
  const currentTab = event.target.closest("[data-dashboard-tab]");
  if (!currentTab) return;
  const currentIndex = dashboardTabs.indexOf(currentTab);
  let nextIndex;
  if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % dashboardTabs.length;
  else if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + dashboardTabs.length) % dashboardTabs.length;
  else if (event.key === "Home") nextIndex = 0;
  else if (event.key === "End") nextIndex = dashboardTabs.length - 1;
  else return;
  event.preventDefault();
  const nextTab = dashboardTabs[nextIndex];
  activateDashboardTab(nextTab);
  nextTab.focus();
});
$("#player-search").addEventListener("input", renderPlayers);
$("#close-history").addEventListener("click", () => {
  activePlayerId = null;
  $("#player-history").classList.add("hidden");
});
$("#match-form").elements.date.value = new Date().toISOString().slice(0, 10);
$("#booking-start-form").elements.date.value = new Date().toISOString().slice(0, 10);

loadData().catch((error) => {
  showToast(error.message, true);
  $("#last-updated").textContent = "Server non raggiungibile";
});
window.setInterval(() => loadData().catch(() => {}), 30000);
