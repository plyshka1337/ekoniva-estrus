"use strict";

const $ = (id) => document.getElementById(id);
const roles = { technician: "Техник", zootechnician: "Зоотехник", manager: "Руководитель", admin: "Администратор" };
const states = {
  normal: "Норма", estrus_signal: "Признаки охоты", recovery: "Завершение эпизода",
  missing: "Пропуск", no_data: "Нет данных", insufficient_history: "Сбор истории",
  open: "Открыто", upcoming: "Ожидается", expired: "Истекло", no_window: "Без окна",
};
const actions = { confirm_alert: "Подтверждение алерта", export_1c: "Заявка в макет 1С" };
const outcomes = {
  denied: "Отказано", success: "Подтверждён", already_confirmed: "Уже подтверждён",
  created: "Заявка создана", already_created: "Уже создана", conflict: "Параметры изменены",
  not_found: "Алерт не найден", not_confirmed: "Нет подтверждения", unavailable: "Сервис недоступен",
};
const windowSources = {
  estimated_start: "Окно отсчитано от оценённого начала охоты.",
  fallback_no_start: "Резервное окно отсчитано от времени алерта.",
};
const priority = { open: 0, upcoming: 1, expired: 2, no_window: 3 };
const hour = 3600000;
const fullTime = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "UTC", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
});
const historicalTime = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "UTC", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
});
const hhmm = new Intl.DateTimeFormat("ru-RU", { timeZone: "UTC", hour: "2-digit", minute: "2-digit" });
const number = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const timeStep = $("time-step");
const replayDate = $("replay-date");
const search = $("cow-search");
const filter = $("queue-filter");
const tabs = $("navigation").querySelectorAll("button[data-view]");
const pageSize = 50;
let active = null;
let configuration = null;
let filterTimer;

const dateTime = (ts) => ts == null || ts === "" ? "—" : fullTime.format(new Date(ts));
const numeric = (value) => value == null || value === "" ? "—" : number.format(value);
const alertKey = (row) => `${row.cow_id}/${Date.parse(row.alert_ts)}`;
const cowLabel = (id) => active?.cowLabels?.get(id) || id;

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
  if (response.status === 401) throw new Error(configuration?.named_accounts ? "Неверный логин или пароль." : "Неверная роль или пароль.");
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

function renderReplayQueue(queue = queueAt(active.run.steps[Number(timeStep.value)])) {
  const query = search.value.trim().toLowerCase();
  const view = filter.value;
  const visible = queue.filter((cow) => {
    if (!cowLabel(cow.cow_id).toLowerCase().includes(query) && !cow.cow_id.toLowerCase().includes(query)) return false;
    if (view === "open") return cow.window === "open";
    if (view === "no_data") return cow.status === "no_data";
    if (view === "pending") return cow.alert && !cow.alert.confirmed_by;
    return true;
  });
  renderQueue(visible, queue.length);
}

function renderQueue(queue, total, registered = total) {
  $("queue-count").textContent = `${queue.length} из ${total}`;
  $("queue-empty").hidden = queue.length > 0;
  $("queue-table").hidden = queue.length === 0;
  $("queue-empty-text").textContent = registered ? "По заданным условиям коров нет." : "В потоке пока нет зарегистрированных коров.";
  $("clear-filters").hidden = !registered;
  $("queue-rows").replaceChildren(...queue.map((cow) => {
    const selected = cow.cow_id === active.cowId;
    const row = node("tr", "");
    row.classList.toggle("selected", selected);
    const link = node("button", cowLabel(cow.cow_id));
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
  const historical = active.run.data_kind === "file_replay";
  const timestamp = historical ? `${historicalTime.format(new Date(step.ts))} · часы прогона` : `${dateTime(step.ts)} UTC`;
  if (historical) replayDate.value = step.ts.slice(0, 10);
  $("model-time").textContent = timestamp;
  timeStep.setAttribute("aria-valuetext", timestamp);
  $("prev-step").disabled = timeStep.value === timeStep.min;
  $("next-step").disabled = timeStep.value === timeStep.max;
  $("cow-count").textContent = queue.length;
  $("open-count").textContent = queue.filter((cow) => cow.window === "open").length;
  $("offline-count").textContent = queue.filter((cow) => cow.status === "no_data").length;
  renderReplayQueue(queue);
  const cow = queue.find((item) => item.cow_id === active.cowId);
  renderCard(cow, Date.parse(step.ts));
}

function renderCard(cow, now) {
  const container = $("card-content");
  plotObserver.disconnect();
  $("card-title").textContent = cowLabel(active.cowId) || "Карточка коровы";
  $("card-status").hidden = !cow;
  const confirmation = active.confirmation;
  message("card-message", confirmation?.cowId === active.cowId ? confirmation?.text : "", confirmation?.error);
  if (!cow) {
    container.replaceChildren(node("p", active.cowId ? "В этом интервале состояние коровы недоступно." : "Выберите корову из очереди."));
    return;
  }
  badge($("card-status"), cow.status);
  const card = active.cards.get(cow.cow_id);
  if (!card || (active.mode === "live" && Date.parse(card.through) !== now)) {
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
  const profile = active.run?.daily_profile;
  const fitThrough = Date.parse(profile?.fit_through);
  const daily = now > fitThrough && Object.hasOwn(profile.cows, cow.cow_id)
    ? profile.cows[cow.cow_id].hours : null;
  const last = readings.at(-1);
  const current = Date.parse(last?.ts) === now ? last : null;
  const lastTs = active.mode === "live" ? cow.last_valid_ts : last?.ts;
  field("last-reading").textContent = dateTime(lastTs);
  field("baseline").textContent = `${numeric(cow.baseline_activity)} / ${numeric(cow.baseline_rumination)}`;
  field("activity").textContent = `${numeric(current?.activity)} усл. ед.`;
  field("rumination").textContent = `${numeric(current?.rumination)} мин`;
  const qualityNote = field("quality-note");
  if (["missing", "no_data"].includes(cow.status)) {
    qualityNote.hidden = false;
    qualityNote.textContent = lastTs ? `После последнего валидного пакета прошло ${number.format((now - Date.parse(lastTs)) / hour)} ч.`
      : "В истории пока нет валидных пакетов.";
  }
  const issued = Date.parse(cow.alert?.alert_ts);
  const alertInPlot = issued >= now - 24 * hour && issued <= now;
  field("alert-marker").hidden = !alertInPlot;
  field("daily-profile").hidden = !daily;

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
    const allowed = active.can_confirm;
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
    const interval = (active.run?.step_hours || 2) * hour;
    const expected = new Map();
    if (daily) {
      for (let ts = now - 24 * hour; ts <= now; ts += interval) {
        const value = daily[new Date(ts).getUTCHours()]?.[key];
        if (ts > fitThrough && Number.isFinite(value)) expected.set(ts, value);
      }
    }
    canvas.drawPlot = () => plot(canvas, values, baseline, now, interval, alertInPlot ? issued : null, expected);
    plotObserver.observe(canvas);
  }
}

function plot(canvas, values, baseline, end, interval, alertTs, expected) {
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
  const max = Math.ceil(Math.max(10, Number(baseline), ...expected.values(), ...points.map(([, value]) => value ?? 0)) / 10) * 10;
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
  if (baseline != null && baseline !== "") {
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
  if (expected.size) {
    ctx.strokeStyle = "#6b498c";
    ctx.setLineDash([2, 3]);
    trace(ctx, points.map(([ts]) => [ts, expected.get(ts)]), x, y);
    ctx.setLineDash([]);
  }
  const color = canvas.dataset.plot === "activity" ? "#2855a2" : "#237356";
  ctx.strokeStyle = ctx.fillStyle = color;
  ctx.lineWidth = 2;
  trace(ctx, points, x, y);
  for (const [ts, value] of points) {
    if (value === undefined) continue;
    ctx.beginPath();
    ctx.arc(x(ts), y(value), 2.4, 0, 2 * Math.PI);
    ctx.fill();
  }
}

function trace(ctx, points, x, y) {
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
}

const plotObserver = new ResizeObserver((entries) => {
  if (!active) return;
  for (const { target } of entries) target.drawPlot();
});

function liveChartTime(cow) {
  const {as_of, stream} = active.snapshot;
  const at = Date.parse(cow?.status_ts || stream.processed_through || as_of);
  return Math.floor(at / (2 * hour)) * 2 * hour;
}

function renderLive() {
  if (!active.snapshot) return;
  const {summary, stream, total, items} = active.snapshot;
  $("live-through").textContent = stream.processed_through ? `${dateTime(stream.processed_through)} UTC` : "—";
  $("cow-count").textContent = summary.cows;
  $("open-count").textContent = summary.open;
  $("offline-count").textContent = summary.offline;
  const state = stream.ready ? "Поток на связи" : "Данные потока могут быть устаревшими";
  message("source-note", `${state} · срез ${dateTime(active.snapshot.as_of)} UTC`, !stream.ready);
  const cow = items.find((item) => item.cow_id === active.cowId) || items[0];
  active.cowId = cow?.cow_id || null;
  renderQueue(items, total, summary.cows);
  $("paging").hidden = total <= pageSize;
  $("previous-page").disabled = active.offset === 0;
  $("next-page").disabled = active.offset + pageSize >= total;
  $("queue-page").textContent = `${active.offset + 1}–${active.offset + items.length} из ${total}`;
  renderCard(cow, liveChartTime(cow));
}

async function refreshLive(offset = active.offset) {
  const session = active;
  const ticket = ++session.queueTicket;
  const params = new URLSearchParams({limit: pageSize, offset, q: search.value.trim(), state: filter.value});
  try {
    const snapshot = await request(`/stream/queue?${params}`, session.token);
    if (active !== session || ticket !== session.queueTicket) return;
    if (offset > 0 && !snapshot.items.length) {
      refreshLive(Math.max(0, Math.ceil(snapshot.total / pageSize) - 1) * pageSize);
      return;
    }
    session.offset = offset;
    session.snapshot = {
      ...snapshot,
      items: snapshot.items.map((row) => ({
        ...row, window: row.window_status, alert: row.alert_ts ? row : null,
      })),
    };
    renderLive();
    if (session.cowId) loadCard(session);
  } catch (error) {
    if (active === session && ticket === session.queueTicket) message("source-note", error.message, true);
  }
}

function renderWorkspace() {
  if (active.mode === "live") renderLive();
  else render();
}

async function selectCow(cowId) {
  active.cowId = cowId;
  renderWorkspace();
  await loadCard(active);
}

async function loadCard(session) {
  const cowId = session.cowId;
  const live = session.mode === "live";
  const cow = session.snapshot?.items.find((item) => item.cow_id === cowId);
  const through = live ? new Date(liveChartTime(cow)).toISOString() : null;
  const key = `${cowId}/${through || "replay"}`;
  if (session.cards.get(cowId)?.through === through || session.pending.has(key)) return;
  session.pending.add(key);
  const url = `/cows/${encodeURIComponent(cowId)}`;
  let card;
  try {
    card = live ? {readings: await request(`${url}/readings?${new URLSearchParams({through})}`, session.token)}
      : await request(url, session.token);
  } catch (error) {
    card = {error: error.message};
  } finally {
    session.pending.delete(key);
  }
  const newer = live && Date.parse(session.cards.get(cowId)?.through) > Date.parse(through);
  if (!newer) session.cards.set(cowId, {...card, through});
  if (active === session && session.cowId === cowId) renderWorkspace();
}

async function confirmAlert(alert) {
  const session = active;
  if (session.confirming) return;
  session.confirming = true;
  session.confirmation = null;
  renderWorkspace();
  try {
    const params = new URLSearchParams({ alert_ts: alert.alert_ts });
    const result = await request(`/alerts/${encodeURIComponent(alert.cow_id)}/confirm?${params}`, session.token, "POST");
    session.confirmation = { cowId: alert.cow_id, text: outcomes[result.status] };
    alert.confirmed_by = result.confirmed_by;
  } catch (error) {
    session.confirmation = { cowId: alert.cow_id, text: error.message, error: true };
  } finally {
    session.confirming = false;
  }
  if (active !== session) return;
  renderWorkspace();
  if (session.mode === "live") refreshLive();
}

function renderEvaluation(run) {
  const metrics = run.metrics;
  const historical = run.data_kind === "file_replay";
  $("evaluation-title").textContent = historical ? "Архив измерений" : "Оценка детекции";
  message("evaluation-source", historical && run.source ? `Источник данных · ${run.source}` : "");
  const items = metrics ? [
    ["Задано событий", metrics.true_events], ["Обнаружено (TP)", metrics.TP],
    ["Ложных (FP)", metrics.FP], ["Пропущено (FN)", metrics.FN],
    ["Попаданий в окно", `${metrics.window_hits} / ${metrics.recommendations}`],
  ] : [["Пакеты измерений", run.packets], ["Алертов сформировано", run.alert_keys.length]];
  $("evaluation-note").textContent = metrics
    ? "Алерты сопоставлены с разметкой прогона."
    : "Разметка охоты отсутствует. Доступен технический результат обработки измерений.";
  $("evaluation-table").hidden = !metrics;
  $("run-totals").replaceChildren(...items.map(([label, count]) => {
    const element = node("div", "");
    element.append(node("dt", label), node("dd", count));
    return element;
  }));
  $("evaluation-rows").replaceChildren(...run.matches.map((match) => {
    const row = node("tr", "");
    const label = { TP: "Обнаружено", FN: "Пропущено" }[match.outcome] || "Ложный алерт";
    row.append(node("td", cowLabel(match.cow_id)), node("td", dateTime(match.true_start)), node("td", label));
    return row;
  }));
  const profile = run.daily_profile;
  $("daily-fit").hidden = !profile;
  if (profile) {
    const boundary = historicalTime.format(new Date(profile.fit_through));
    $("daily-fit-note").textContent = `Подгонка по ${boundary} включительно по часам прогона. Средняя абсолютная ошибка на следующих измерениях указана для суточного профиля и одной общей медианы. Алерты рассчитаны по исходному правилу.`;
    const errors = (values) => `${numeric(values.daily)} / ${numeric(values.constant)}`;
    $("daily-fit-rows").replaceChildren(...Object.entries(profile.cows).map(([cowId, fit]) => {
      const row = node("tr", "");
      row.append(...[cowLabel(cowId), `${fit.fit_packets} / ${fit.holdout_packets}`, errors(fit.mae.activity), errors(fit.mae.rumination)]
        .map((text) => node("td", text)));
      return row;
    }));
  }
}

async function loadAudit(session) {
  message("audit-message", "Загружаем журнал…");
  try {
    const entries = await request("/audit", session.token);
    if (active !== session) return;
    message("audit-message", entries.length ? "" : "Записей пока нет.");
    $("audit-table").hidden = !entries.length;
    $("audit-rows").replaceChildren(...entries.map((item) => {
      const row = node("tr", "");
      const role = roles[item.role] || item.role;
      const subject = item.username === item.role ? role : `${item.username} · ${role}`;
      row.append(...[dateTime(item.created_at), subject, cowLabel(item.cow_id),
        actions[item.action] || item.action, outcomes[item.outcome] || item.outcome]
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

async function loadConfiguration() {
  const response = await fetch("/workspace/config", {cache: "no-store", signal: AbortSignal.timeout(10000)});
  if (!response.ok) throw new Error("Не удалось получить настройки входа.");
  configuration = await response.json();
  const named = configuration.named_accounts;
  $("role").hidden = $("role-label").hidden = named;
  $("role").disabled = named;
  $("username").hidden = $("username-label").hidden = !named;
  $("username").disabled = !named;
  $("username").required = named;
  return configuration;
}

const configurationReady = loadConfiguration().catch((error) => {
  message("login-feedback", error.message, true);
  return null;
});

async function openReplay(session) {
  const run = await request("/demo/run", session.token);
  const records = await request("/alerts", session.token);
  const wanted = new Set(run.alert_keys.map(alertKey));
  const alerts = records.filter((row) => wanted.has(alertKey(row)));
  if (alerts.length !== wanted.size) throw new Error("Алерты прогона ещё недоступны в PostgreSQL.");
  const isOpen = (cow) => cow.window_status === "open";
  const demo = run.steps.findIndex((step) => step.cows.some(isOpen) && step.cows.some((cow) => cow.status === "no_data"));
  const profileStart = run.daily_profile ? Date.parse(run.daily_profile.fit_through) + 24 * hour : -Infinity;
  const focus = Math.max(0, demo >= 0 ? demo : run.steps.findIndex((step) => Date.parse(step.ts) >= profileStart && step.cows.some(isOpen)));
  const first = run.steps[focus];
  session.run = run;
  session.alerts = alerts;
  if (run.data_kind === "file_replay") {
    const ids = run.steps[0].cows.map((cow) => cow.cow_id).sort();
    session.cowLabels = new Map(ids.map((id, index) => [id, `Корова ${String(index + 1).padStart(3, "0")}`]));
  }
  session.cowId = (first.cows.find(isOpen) || first.cows[0]).cow_id;
  timeStep.max = run.steps.length - 1;
  timeStep.value = focus;
  $("replay-calendar").hidden = run.data_kind !== "file_replay";
  replayDate.min = run.steps[0].ts.slice(0, 10);
  replayDate.max = run.steps.at(-1).ts.slice(0, 10);
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if ($("login").disabled) return;
  $("login").disabled = true;
  message("login-feedback");
  const password = $("password");
  try {
    const config = await configurationReady || await loadConfiguration();
    const username = config.named_accounts ? $("username").value.trim() : $("role").value;
    if (!username) throw new Error("Введите логин.");
    const bytes = new TextEncoder().encode(`${username}:${password.value}`);
    const token = `Basic ${btoa(String.fromCharCode(...bytes))}`;
    const identity = await request("/workspace/session", token);
    const session = {...identity, token, cards: new Map(), pending: new Set(), offset: 0, queueTicket: 0};
    const live = identity.mode === "live";
    if (!live) await openReplay(session);
    active = session;
    search.value = "";
    filter.value = "all";
    $("session-role").textContent = config.named_accounts ? `${identity.username} · ${roles[identity.role]}` : roles[identity.role];
    $("session").hidden = $("navigation").hidden = $("dashboard").hidden = false;
    $("signin").hidden = true;
    $("navigation").querySelector('[data-view="audit"]').hidden = identity.role !== "admin";
    $("navigation").querySelector('[data-view="evaluation"]').hidden = live;
    $("replay-time").hidden = live;
    $("live-time").hidden = !live;
    $("paging").hidden = true;
    showView("monitor");
    if (live) {
      for (const id of ["cow-count", "open-count", "offline-count", "live-through"]) $(id).textContent = "—";
      $("queue-empty").hidden = $("queue-table").hidden = true;
      renderCard(null, null);
      message("source-note", "Загружаем состояние потока…");
      refreshLive(0);
    } else {
      const {run} = session;
      const label = run.data_kind === "file_replay" ? "Архив измерений" : "";
      message("source-note", label);
      renderEvaluation(run);
      selectCow(session.cowId);
    }
  } catch (error) {
    message("login-feedback", error.message, true);
  } finally {
    password.value = "";
    $("login").disabled = false;
  }
});

$("logout").addEventListener("click", () => {
  active = null;
  clearTimeout(filterTimer);
  plotObserver.disconnect();
  $("dashboard").hidden = $("session").hidden = $("navigation").hidden = $("audit-table").hidden = true;
  $("queue-rows").replaceChildren();
  $("card-content").replaceChildren();
  $("audit-rows").replaceChildren();
  message("audit-message");
  $("signin").hidden = false;
  $(configuration?.named_accounts ? "username" : "role").focus();
});

for (const tab of tabs) {
  tab.addEventListener("click", () => {
    if (active && !tab.hidden) showView(tab.dataset.view);
  });
}

function updateFilters() {
  clearTimeout(filterTimer);
  if (!active) return;
  if (active.mode === "live") refreshLive(0);
  else renderReplayQueue();
}

search.addEventListener("input", () => {
  clearTimeout(filterTimer);
  if (active?.mode === "live") {
    active.queueTicket += 1;
    filterTimer = setTimeout(updateFilters, 250);
  } else {
    updateFilters();
  }
});
filter.addEventListener("change", updateFilters);
$("clear-filters").addEventListener("click", () => {
  search.value = "";
  filter.value = "all";
  updateFilters();
  search.focus();
});

timeStep.addEventListener("input", render);
replayDate.addEventListener("change", () => {
  if (!active?.run || !replayDate.checkValidity() || !replayDate.value) return;
  const index = active.run.steps.findIndex((step) => step.ts.startsWith(replayDate.value));
  if (index >= 0) {
    timeStep.value = index;
    render();
  }
});
$("prev-step").addEventListener("click", () => { timeStep.stepDown(); render(); });
$("next-step").addEventListener("click", () => { timeStep.stepUp(); render(); });
$("refresh-live").addEventListener("click", () => refreshLive());
$("previous-page").addEventListener("click", () => refreshLive(Math.max(0, active.offset - pageSize)));
$("next-page").addEventListener("click", () => refreshLive(active.offset + pageSize));
setInterval(() => {
  if (active?.mode === "live" && !$("monitor").hidden && !document.hidden && !active.confirming) refreshLive();
}, 30000);
