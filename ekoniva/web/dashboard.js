"use strict";

const $ = (id) => document.getElementById(id);
const roles = { technician: "Техник", zootechnician: "Зоотехник", manager: "Руководитель", admin: "Администратор" };
const states = {
  normal: "Норма", estrus_signal: "Признаки охоты", recovery: "Завершение эпизода",
  missing: "Пропуск", no_data: "Нет данных", insufficient_history: "Сбор истории",
  open: "Открыто", upcoming: "Ожидается", expired: "Истекло", no_window: "Без окна",
};
const outcomes = { denied: "Отказано", success: "Подтверждён", already_confirmed: "Уже подтверждён" };
const windowSources = {
  estimated_start: "Окно отсчитано от оценённого начала охоты.",
  fallback_no_start: "Резервное окно отсчитано от времени алерта.",
};
const priority = { open: 0, upcoming: 1, expired: 2, no_window: 3 };
const hour = 3600000;
const fullTime = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "UTC", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
});
const hhmm = new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC", hour: "2-digit", minute: "2-digit" });
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const timeStep = $("time-step");
const search = $("cow-search");
const filter = $("queue-filter");
const tabs = $("navigation").querySelectorAll("button[data-view]");
let active = null;

const dateTime = (ts) => ts == null || ts === "" ? "—" : fullTime.format(new Date(ts));
const numeric = (value) => value == null || value === "" ? "—" : number.format(value);
const alertKey = (row) => `${row.cow_id}/${Date.parse(row.alert_ts)}`;

function node(tag, value) {
  const element = document.createElement(tag);
  element.textContent = value;
  return element;
}

function badge(element, state) {
  element.classList.add("badge");
  element.textContent = states[state] || state;
  element.dataset.state = state;
  return element;
}

function message(id, text = "", error = false) {
  const element = $(id);
  element.textContent = text;
  element.hidden = !text;
  element.classList.toggle("error", error);
}

async function request(url, token, method = "GET") {
  const response = await fetch(url, {
    method,
    headers: { Authorization: token },
    credentials: "omit",
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
  });
  if (response.status === 401) throw new Error("Неверная роль или пароль.");
  if (response.status === 403) throw new Error("Недостаточно прав для подтверждения алерта.");
  if (response.status === 503 && url === "/demo/run") {
    const body = await response.json();
    throw new Error(body.detail);
  }
  if (!response.ok) throw new Error(`Запрос завершился ошибкой (${response.status}). Повторите попытку.`);
  return response.json();
}

function formatWindow(row) {
  if (!row?.window_start || !row.window_end) return "—";
  const start = new Date(row.window_start);
  const end = new Date(row.window_end);
  if (start.toISOString().slice(0, 10) !== end.toISOString().slice(0, 10)) {
    return `${fullTime.format(start)} – ${fullTime.format(end)}`;
  }
  return `${hhmm.format(start)}–${hhmm.format(end)}`;
}

function queueAt(step) {
  const latest = new Map();
  for (const alert of active.alerts) {
    if (Date.parse(alert.alert_ts) > Date.parse(step.ts)) continue;
    if (!latest.has(alert.cow_id) || Date.parse(latest.get(alert.cow_id).alert_ts) < Date.parse(alert.alert_ts)) {
      latest.set(alert.cow_id, alert);
    }
  }
  return step.cows.map((cow) => ({
    ...cow, alert: latest.get(cow.cow_id), window: cow.window_status || "no_window",
  })).sort((a, b) => (
    priority[a.window] - priority[b.window]
    || (Date.parse(a.alert?.window_end) || Infinity) - (Date.parse(b.alert?.window_end) || Infinity)
    || a.cow_id.localeCompare(b.cow_id)
  ));
}

function renderQueue(queue = queueAt(active.run.steps[Number(timeStep.value)])) {
  const query = search.value.trim().toLowerCase();
  const view = filter.value;
  const visible = queue.filter((cow) => {
    if (!cow.cow_id.toLowerCase().includes(query)) return false;
    if (view === "open") return cow.window === "open";
    if (view === "no_data") return cow.status === "no_data";
    if (view === "pending") return cow.alert && !cow.alert.confirmed_by;
    return true;
  });
  $("queue-count").textContent = `${visible.length} из ${queue.length}`;
  $("queue-empty").hidden = visible.length > 0;
  $("queue-table").hidden = visible.length === 0;
  $("queue-rows").replaceChildren(...visible.map((cow) => {
    const selected = cow.cow_id === active.cowId;
    const row = node("tr", "");
    row.classList.toggle("selected", selected);
    const link = node("button", cow.cow_id);
    link.type = "button";
    link.className = "cow-link";
    link.setAttribute("aria-pressed", String(selected));
    link.addEventListener("click", () => {
      selectCow(cow.cow_id);
      $("card-title").focus();
    });
    const cowCell = row.insertCell();
    cowCell.append(link);
    row.insertCell().append(badge(node("span", ""), cow.status));
    const windowCell = row.insertCell();
    windowCell.className = "window-cell";
    windowCell.append(badge(node("span", ""), cow.window));
    if (cow.alert) {
      const hours = node("small", formatWindow(cow.alert));
      hours.className = "window-hours";
      windowCell.append(hours);
      windowCell.append(node("small", cow.alert.confirmed_by ? "Алерт подтверждён" : "Ожидает подтверждения"));
    }
    return row;
  }));
}

function render() {
  const step = active.run.steps[Number(timeStep.value)];
  const queue = queueAt(step);
  const timestamp = `${dateTime(step.ts)} UTC`;
  $("model-time").textContent = timestamp;
  timeStep.setAttribute("aria-valuetext", timestamp);
  $("prev-step").disabled = timeStep.value === timeStep.min;
  $("next-step").disabled = timeStep.value === timeStep.max;
  $("cow-count").textContent = queue.length;
  $("open-count").textContent = queue.filter((cow) => cow.window === "open").length;
  $("offline-count").textContent = queue.filter((cow) => cow.status === "no_data").length;
  renderQueue(queue);
  const cow = queue.find((item) => item.cow_id === active.cowId);
  renderCard(cow, Date.parse(step.ts));
}

function renderCard(cow, now) {
  const container = $("card-content");
  plotObserver.disconnect();
  $("card-title").textContent = active.cowId;
  $("card-status").hidden = !cow;
  message("card-message", active.confirmation?.cowId === active.cowId ? active.confirmation.text : "",
    active.confirmation?.error);
  if (!cow) {
    container.replaceChildren(node("p", "В этом интервале состояние коровы недоступно."));
    return;
  }
  badge($("card-status"), cow.status);
  const card = active.cards.get(cow.cow_id);
  if (!card) {
    container.replaceChildren(node("p", "Загружаем измерения…"));
    return;
  }
  if (card.error) {
    const retry = node("button", "Повторить запрос");
    retry.type = "button";
    retry.className = "button subtle";
    retry.addEventListener("click", () => {
      active.cards.delete(cow.cow_id);
      selectCow(cow.cow_id);
    });
    container.replaceChildren(node("p", card.error), retry);
    return;
  }

  const fragment = $("card-template").content.cloneNode(true);
  const field = (name) => fragment.querySelector(`[data-field="${name}"]`);
  const readings = card.readings.filter((row) => Date.parse(row.ts) <= now && row.quality_flag.trim().toLowerCase() === "ok"
    && Number.isFinite(row.activity) && Number.isFinite(row.rumination));
  const last = readings.at(-1);
  const current = Date.parse(last?.ts) === now ? last : null;
  field("last-reading").textContent = dateTime(last?.ts);
  field("baseline").textContent = `${numeric(cow.baseline_activity)} / ${numeric(cow.baseline_rumination)}`;
  field("activity").textContent = `${numeric(current?.activity)} усл. ед.`;
  field("rumination").textContent = `${numeric(current?.rumination)} мин`;
  const qualityNote = field("quality-note");
  if (["missing", "no_data"].includes(cow.status)) {
    qualityNote.hidden = false;
    qualityNote.textContent = last ? `После последнего валидного пакета прошло ${number.format((now - Date.parse(last.ts)) / hour)} ч.`
      : "В истории пока нет валидных пакетов.";
  }
  const issued = Date.parse(cow.alert?.alert_ts);
  const alertInPlot = issued >= now - 24 * hour && issued <= now;
  field("alert-marker").hidden = !alertInPlot;

  if (cow.alert) {
    field("alert-empty").hidden = true;
    field("alert-details").hidden = false;
    field("window").textContent = formatWindow(cow.alert);
    badge(field("window-status"), cow.window);
    const source = windowSources[cow.window_source] || "";
    field("window-source").textContent = cow.window === "expired"
      ? `${source} Окно завершилось ${dateTime(cow.alert.window_end)}.`.trim() : source;
    field("alert-ts").textContent = dateTime(cow.alert.alert_ts);
    field("onset").textContent = dateTime(cow.alert.estrus_start_est);
    const confirmedBy = cow.alert.confirmed_by;
    field("confirmed-by").hidden = !confirmedBy;
    if (confirmedBy) field("confirmed-by").textContent = `Подтверждение · ${roles[confirmedBy] || confirmedBy}`;
    const button = field("confirm");
    const allowed = active.run.can_confirm;
    field("confirm-access").hidden = Boolean(confirmedBy) || allowed;
    button.hidden = Boolean(confirmedBy) || !allowed;
    button.disabled = active.confirming;
    button.addEventListener("click", () => confirmAlert(cow.alert));
  }

  container.replaceChildren(fragment);
  for (const canvas of container.querySelectorAll("canvas")) {
    const key = canvas.dataset.plot;
    const baseline = cow[`baseline_${key}`];
    const label = key === "activity" ? "Активность" : "Жвачка";
    canvas.setAttribute("aria-label", `${label} за 24 часа. На выбранном шаге ${numeric(current?.[key])}, норма ${numeric(baseline)}`);
    const values = new Map(readings.map((row) => [Date.parse(row.ts), row[key]]));
    canvas.drawPlot = () => plot(canvas, values, baseline, now, active.run.step_hours * hour, alertInPlot ? issued : null);
    plotObserver.observe(canvas);
  }
}

function plot(canvas, values, baseline, end, interval, alertTs) {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.scale(ratio, ratio);
  ctx.font = "11px system-ui";
  const start = end - 24 * hour;
  const points = [];
  for (let ts = start; ts <= end; ts += interval) points.push([ts, values.get(ts)]);
  const max = Math.ceil(Math.max(10, Number(baseline), ...points.map(([, value]) => value ?? 0)) / 10) * 10;
  const x = (ts) => 32 + (width - 51) * (ts - start) / (end - start);
  const y = (value) => 10 + (height - 33) * (1 - value / max);

  ctx.strokeStyle = "#dfe6f0";
  ctx.fillStyle = "#516076";
  for (const tick of [0, max / 2, max]) {
    ctx.beginPath();
    ctx.moveTo(x(start), y(tick));
    ctx.lineTo(x(end), y(tick));
    ctx.stroke();
    ctx.fillText(String(tick), 0, y(tick) + 3);
  }
  ctx.textAlign = "center";
  for (const offset of [0, 6, 12, 18, 24]) {
    const ts = start + offset * hour;
    ctx.fillText(hhmm.format(ts), x(ts), height - 5);
  }
  if (baseline !== "") {
    ctx.strokeStyle = "#7b8b9e";
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(x(start), y(Number(baseline)));
    ctx.lineTo(x(end), y(Number(baseline)));
    ctx.stroke();
    ctx.setLineDash([]);
  }
  if (alertTs !== null) {
    ctx.strokeStyle = "#a45b40";
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(x(alertTs), y(max));
    ctx.lineTo(x(alertTs), y(0));
    ctx.stroke();
    ctx.setLineDash([]);
  }
  const color = canvas.dataset.plot === "activity" ? "#2855a2" : "#237356";
  ctx.strokeStyle = ctx.fillStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  let joined = false;
  for (const [ts, value] of points) {
    if (value === undefined) {
      joined = false;
      continue;
    }
    if (joined) ctx.lineTo(x(ts), y(value));
    else ctx.moveTo(x(ts), y(value));
    joined = true;
  }
  ctx.stroke();
  for (const [ts, value] of points) {
    if (value === undefined) continue;
    ctx.beginPath();
    ctx.arc(x(ts), y(value), 2.4, 0, 2 * Math.PI);
    ctx.fill();
  }
}

const plotObserver = new ResizeObserver((entries) => {
  if (!active) return;
  for (const { target } of entries) target.drawPlot();
});

async function selectCow(cowId) {
  const session = active;
  session.cowId = cowId;
  render();
  if (session.cards.has(cowId) || session.pending.has(cowId)) return;
  session.pending.add(cowId);
  try {
    session.cards.set(cowId, await request(`/cows/${encodeURIComponent(cowId)}`, session.token));
  } catch (error) {
    session.cards.set(cowId, { error: error.message });
  } finally {
    session.pending.delete(cowId);
  }
  if (active === session && session.cowId === cowId) render();
}

async function confirmAlert(alert) {
  const session = active;
  if (session.confirming) return;
  session.confirming = true;
  session.confirmation = null;
  render();
  try {
    const params = new URLSearchParams({ alert_ts: alert.alert_ts });
    const result = await request(`/alerts/${encodeURIComponent(alert.cow_id)}/confirm?${params}`, session.token, "POST");
    session.confirmation = { cowId: alert.cow_id, text: outcomes[result.status] };
    // Уточняем автора, если подтверждение успели записать из другой вкладки.
    if (result.status === "already_confirmed") {
      const saved = await request("/alerts", session.token);
      alert.confirmed_by = saved.find((row) => alertKey(row) === alertKey(alert))?.confirmed_by;
    } else {
      alert.confirmed_by = session.role;
    }
  } catch (error) {
    session.confirmation = { cowId: alert.cow_id, text: error.message, error: true };
  } finally {
    session.confirming = false;
  }
  if (active !== session) return;
  render();
}

function renderEvaluation(run) {
  const metrics = run.metrics;
  const items = [
    ["Задано событий", metrics.true_events], ["Обнаружено (TP)", metrics.TP],
    ["Ложных (FP)", metrics.FP], ["Пропущено (FN)", metrics.FN],
    ["Попаданий в окно", `${metrics.window_hits} / ${metrics.recommendations}`],
  ];
  $("run-totals").replaceChildren(...items.map(([label, count]) => {
    const element = node("div", "");
    element.append(node("dt", label), node("dd", count));
    return element;
  }));
  $("evaluation-rows").replaceChildren(...run.matches.map((match) => {
    const row = node("tr", "");
    const label = { TP: "Обнаружено", FN: "Пропущено" }[match.outcome] || "Ложный алерт";
    row.append(node("td", match.cow_id), node("td", dateTime(match.true_start)), node("td", label));
    return row;
  }));
}

async function loadAudit(session) {
  message("audit-message", "Загружаем журнал…");
  try {
    const entries = await request("/audit", session.token);
    if (active !== session) return;
    message("audit-message", entries.length ? "" : "Подтверждений пока нет.");
    $("audit-table").hidden = !entries.length;
    $("audit-rows").replaceChildren(...entries.map((item) => {
      const row = node("tr", "");
      row.append(...[dateTime(item.created_at), roles[item.role] || item.role, item.cow_id, outcomes[item.outcome] || item.outcome]
        .map((value) => node("td", value)));
      return row;
    }));
  } catch (error) {
    if (active === session) message("audit-message", error.message, true);
  }
}

function showView(view) {
  for (const tab of tabs) {
    const selected = tab.dataset.view === view;
    $(tab.dataset.view).hidden = !selected;
    if (selected) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  $(view).querySelector("h1").focus();
  if (view === "audit") loadAudit(active);
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if ($("login").disabled) return;
  $("login").disabled = true;
  message("login-feedback");
  const role = $("role").value;
  const password = $("password");
  try {
    const bytes = new TextEncoder().encode(`${role}:${password.value}`);
    const token = `Basic ${btoa(String.fromCharCode(...bytes))}`;
    const run = await request("/demo/run", token);
    const records = await request("/alerts", token);
    const wanted = new Set(run.alert_keys.map(alertKey));
    const alerts = records.filter((row) => wanted.has(alertKey(row)));
    if (alerts.length !== wanted.size) throw new Error("Алерты прогона ещё недоступны в PostgreSQL.");
    const focus = run.steps.findIndex((step) => step.cows.some((cow) => cow.status === "no_data")
      && step.cows.some((cow) => cow.window_status === "open"));
    const first = run.steps[Math.max(0, focus)];
    const selected = first.cows.find((cow) => cow.window_status === "open") || first.cows[0];
    active = { role, token, run, alerts, cards: new Map(), pending: new Set(), cowId: selected.cow_id };
    timeStep.max = run.steps.length - 1;
    timeStep.value = Math.max(0, focus);
    search.value = "";
    filter.value = "all";
    $("session-role").textContent = roles[role];
    $("session").hidden = $("navigation").hidden = $("dashboard").hidden = false;
    $("signin").hidden = true;
    $("navigation").querySelector('[data-view="audit"]').hidden = role !== "admin";
    renderEvaluation(run);
    showView("monitor");
    selectCow(selected.cow_id);
  } catch (error) {
    message("login-feedback", error.message, true);
  } finally {
    password.value = "";
    $("login").disabled = false;
  }
});

$("logout").addEventListener("click", () => {
  active = null;
  plotObserver.disconnect();
  $("dashboard").hidden = $("session").hidden = $("navigation").hidden = $("audit-table").hidden = true;
  $("queue-rows").replaceChildren();
  $("card-content").replaceChildren();
  $("audit-rows").replaceChildren();
  message("audit-message");
  $("signin").hidden = false;
  $("role").focus();
});

for (const tab of tabs) {
  tab.addEventListener("click", () => {
    if (active && !tab.hidden) showView(tab.dataset.view);
  });
}

search.addEventListener("input", () => renderQueue());
filter.addEventListener("change", () => renderQueue());
$("clear-filters").addEventListener("click", () => {
  search.value = "";
  filter.value = "all";
  renderQueue();
  search.focus();
});

timeStep.addEventListener("input", render);
$("prev-step").addEventListener("click", () => { timeStep.stepDown(); render(); });
$("next-step").addEventListener("click", () => { timeStep.stepUp(); render(); });
