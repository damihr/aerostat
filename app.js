  const FALLBACK_POINTS = [
  { id: "almaly", name: "Алмалинский", pm25: 52, drift: 1.2, lat: 43.2576, lon: 76.9285 },
  { id: "bostandyk", name: "Бостандыкский", pm25: 47, drift: 0.8, lat: 43.2305, lon: 76.9112 },
  { id: "medeu", name: "Медеуский", pm25: 44, drift: 0.6, lat: 43.1976, lon: 77.0172 },
  { id: "auezov", name: "Ауэзовский", pm25: 55, drift: 1.1, lat: 43.2453, lon: 76.8431 },
  { id: "turksib", name: "Турксибский", pm25: 68, drift: 1.5, lat: 43.3137, lon: 76.9443 },
  { id: "nauryzbay", name: "Наурызбайский", pm25: 41, drift: 0.5, lat: 43.1971, lon: 76.7594 },
  { id: "alatau", name: "Алатауский", pm25: 61, drift: 1.4, lat: 43.2848, lon: 76.8046 },
  { id: "zhetysu", name: "Жетысуский", pm25: 65, drift: 1.3, lat: 43.2915, lon: 76.8812 }
];

const profiles = {
  children: "Дети",
  elderly: "Пожилые",
  asthma: "Астматики",
  general: "Общая группа"
};

const sensitivityMap = {
  high: { label: "Высокая", delta: -20 },
  medium: { label: "Средняя", delta: 0 },
  low: { label: "Низкая", delta: 20 }
};

const groupDelta = { children: -25, elderly: -15, asthma: -35, general: 0 };
const BASE_ALERT_PM = 150;
const WATCH_OFFSET_PM = 40;

const DEFAULT = { lat: 43.238949, lon: 76.889709 };

const BACKEND = {
  air: "/api/air-quality",
  config: "/api/config",
  notify: "/api/notify",
  register: "/api/register",
  login: "/api/login",
  profile: "/api/profile",
  refreshMs: 10 * 60 * 1000
};

const STORAGE_KEY = "smart_health_session_v2";

const state = {
  profile: "general",
  sensitivity: "medium",
  channel: "push",
  dataMode: "realtime",
  providerMode: "simulation",
  simulationRunning: true,
  isFetching: false,
  alerts: [],
  lastAlertByPoint: new Map(),
  nearestAqiHistory: [],
  registration: null,
  userLocation: null,
  mapSignature: "",
  authMode: "register"
};

let points = buildFallbackPoints();
let leafletMap = null;
let zonesLayer = null;
let markerLayer = null;
let userMarkerLayer = null;

const $ = (id) => document.getElementById(id);
const ui = {
  map: $("cityMap"),
  rows: $("districtRows"),
  alerts: $("alertsList"),
  chart: $("forecastChart"),
  cityAqi: $("cityAqi"),
  cityAqiLabel: $("cityAqiLabel"),
  highRiskCount: $("highRiskCount"),
  forecastTrend: $("forecastTrend"),
  forecastDirection: $("forecastDirection"),
  lastAlertTime: $("lastAlertTime"),
  lastAlertChannel: $("lastAlertChannel"),
  coverageCount: $("coverageCount"),
  status: $("dataStatus"),
  badge: $("profileBadge"),
  nearestAqiNow: $("nearestAqiNow"),
  nearestAqiSummary: $("nearestAqiSummary"),
  nearestMonitorLabel: $("nearestMonitorLabel"),
  forecastMonitorName: $("forecastMonitorName"),
  forecastPanelTitle: $("forecastPanelTitle"),
  forecastPanelSubtitle: $("forecastPanelSubtitle"),
  channelSegment: $("channelSegment"),
  sourceSegment: $("sourceSegment"),
  editProfileBtn: $("editProfileBtn"),
  registerOpenBtn: $("registerOpenBtn"),
  loginOpenBtn: $("loginOpenBtn"),
  logoutBtn: $("logoutBtn"),
  modal: $("registerModal"),
  form: $("registerForm"),
  error: $("registerError"),
  cancel: $("registerCancelBtn"),
  submit: $("registerSubmitBtn"),
  switchMode: $("registerSwitchMode"),
  title: $("registerTitle"),
  modeLabel: $("registerModeLabel"),
  username: $("usernameInput"),
  password: $("passwordInput"),
  firstName: $("firstNameInput"),
  lastName: $("lastNameInput"),
  group: $("registerGroupSelect"),
  sensitivity: $("registerSensitivitySelect"),
  intervalSelect: $("registerIntervalSelect"),
  thresholdCheck: $("registerThresholdCheck"),
  labelTelegramInterval: $("labelTelegramInterval"),
  labelTelegramThreshold: $("labelTelegramThreshold"),
  telegramBotBlock: $("telegramBotBlock"),
  telegramBotLink: $("telegramBotLink"),
  telegramBotQr: $("telegramBotQr")
};

const fields = {
  firstName: ui.firstName.closest("label"),
  lastName: ui.lastName.closest("label"),
  group: ui.group.closest("label"),
  sensitivity: ui.sensitivity.closest("label")
};

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function sanitizeName(value) {
  return String(value || "").trim().replace(/\s+/g, " ");
}

function sanitizeUsername(value) {
  return String(value || "").trim().toLowerCase().replace(/[^a-z0-9_.-]/g, "");
}

function setStatus(text, tone = "neutral") {
  ui.status.textContent = text;
  ui.status.classList.remove("status-neutral", "status-good", "status-warn", "status-bad");
  ui.status.classList.add(`status-${tone === "good" || tone === "warn" || tone === "bad" ? tone : "neutral"}`);
}

function pm25ToAqi(pm) {
  const bp = [
    [0, 12, 0, 50],
    [12.1, 35.4, 51, 100],
    [35.5, 55.4, 101, 150],
    [55.5, 150.4, 151, 200],
    [150.5, 250.4, 201, 300],
    [250.5, 350.4, 301, 400],
    [350.5, 500.4, 401, 500]
  ];
  for (const [cLow, cHigh, iLow, iHigh] of bp) {
    if (pm >= cLow && pm <= cHigh) {
      return Math.round(((iHigh - iLow) / (cHigh - cLow)) * (pm - cLow) + iLow);
    }
  }
  return 500;
}

function levelFromAqi(aqi) {
  if (aqi <= 50) return "Хороший";
  if (aqi <= 100) return "Умеренный";
  if (aqi <= 150) return "Повышенный";
  if (aqi <= 200) return "Вредный";
  return "Опасный";
}

function mapPmColor(pm) {
  if (pm < 35) return "#43b26f";
  if (pm < 55) return "#e5b244";
  if (pm < 90) return "#eb8449";
  return "#cc4d4d";
}

function trendText(delta) {
  if (delta > 2.4) return { label: "Рост", className: "trend-up" };
  if (delta < -2.4) return { label: "Снижение", className: "trend-down" };
  return { label: "Стабильно", className: "trend-flat" };
}

function recommendation(profile, risk) {
  const rec = {
    children: { watch: "Сократить прогулки.", alert: "Отменить уличные активности." },
    elderly: { watch: "Избегать длительных прогулок.", alert: "Оставаться в помещении." },
    asthma: { watch: "Носить FFP2 и держать ингалятор.", alert: "Максимально ограничить выходы." },
    general: { watch: "Сократить время на улице.", alert: "Минимизировать уличную активность." }
  };
  return risk === "alert" ? rec[profile].alert : rec[profile].watch;
}

function riskByProfile(pm, profile, sensitivity) {
  const alertThreshold = clamp(BASE_ALERT_PM + (groupDelta[profile] ?? 0) + (sensitivityMap[sensitivity]?.delta ?? 0), 70, 220);
  const watchThreshold = clamp(alertThreshold - WATCH_OFFSET_PM, 50, alertThreshold - 10);
  if (pm >= alertThreshold) return { key: "alert", label: "Высокий", className: "risk-alert" };
  if (pm >= watchThreshold) return { key: "watch", label: "Повышенный", className: "risk-watch" };
  return { key: "good", label: "Низкий", className: "risk-good" };
}

function buildFallbackPoints(origin = null) {
  const latD = (origin?.lat ?? DEFAULT.lat) - DEFAULT.lat;
  const lonD = (origin?.lon ?? DEFAULT.lon) - DEFAULT.lon;
  return FALLBACK_POINTS.map((point) => ({
    ...point,
    lat: point.lat + latD,
    lon: point.lon + lonD,
    prevPm25: point.pm25,
    source: "simulation",
    observedAt: null
  }));
}

function distanceKm(lat1, lon1, lat2, lon2) {
  const r = Math.PI / 180;
  const dLat = (lat2 - lat1) * r;
  const dLon = (lon2 - lon1) * r;
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(dLon / 2) ** 2;
  return 6371 * (2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)));
}

function anchorLocation() {
  if (state.userLocation) return state.userLocation;
  if (!points.length) return DEFAULT;
  return {
    lat: points.reduce((sum, point) => sum + point.lat, 0) / points.length,
    lon: points.reduce((sum, point) => sum + point.lon, 0) / points.length
  };
}

function nearestPoint() {
  if (!points.length) return null;
  const anchor = anchorLocation();
  let best = points[0];
  let bestD = distanceKm(anchor.lat, anchor.lon, best.lat, best.lon);
  for (const point of points.slice(1)) {
    const d = distanceKm(anchor.lat, anchor.lon, point.lat, point.lon);
    if (d < bestD) {
      best = point;
      bestD = d;
    }
  }
  return best;
}

function shouldSendAlert(point, risk) {
  if (risk.key === "good") return false;
  const now = Date.now();
  const lastAt = state.lastAlertByPoint.get(point.id) ?? 0;
  const cooldown = risk.key === "alert" ? 15000 : 28000;
  if (now - lastAt < cooldown) return false;
  const delta = point.pm25 - (point.prevPm25 ?? point.pm25);
  if (risk.key === "watch" && state.providerMode === "simulation" && delta < 2.2) return false;
  return true;
}

async function postJson(url, payload) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    throw new Error(String(data?.details || data?.error || `HTTP ${response.status}`));
  }
  return data;
}

async function notifyChannel(alert) {
  if (state.channel === "push") {
    if ("Notification" in window && Notification.permission === "granted") {
      try {
        const notification = new Notification(`${alert.risk} риск: ${alert.district}`, {
          body: `PM2.5 ${alert.pm25}. ${alert.recommendation}`
        });
        setTimeout(() => notification.close(), 6000);
      } catch {
        // ignore
      }
    }
    return;
  }

  if (state.channel === "telegram") {
    try {
      await postJson(BACKEND.notify, { channel: "telegram", alert, user: state.registration });
    } catch (err) {
      setStatus(`Telegram не отправлен: ${err instanceof Error ? err.message : "ошибка"}`, "warn");
    }
  }
}

function evaluateAlerts() {
  const point = nearestPoint();
  if (!point) return;
  const risk = riskByProfile(point.pm25, state.profile, state.sensitivity);
  if (!shouldSendAlert(point, risk)) return;

  const now = new Date();
  const time = now.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const alert = {
    id: `${now.getTime()}-${point.id}`,
    district: point.name,
    pm25: point.pm25.toFixed(0),
    risk: risk.label,
    profile: profiles[state.profile],
    channel: state.channel === "push" ? "Push" : "Telegram",
    recommendation: recommendation(state.profile, risk.key),
    time
  };

  state.alerts.unshift(alert);
  if (state.alerts.length > 16) state.alerts.pop();
  state.lastAlertByPoint.set(point.id, now.getTime());
  ui.lastAlertTime.textContent = time;
  ui.lastAlertChannel.textContent = `Канал: ${alert.channel}`;
  void notifyChannel(alert);
}

function computeNearestMonitorForecast24h() {
  const point = nearestPoint();
  if (!point) {
    return { monitorName: "--", aqiNow: 0, forecastHours: [4, 8, 12, 16, 20, 24], forecastAqi: [0, 0, 0, 0, 0, 0], slope: 0 };
  }

  const aqiNow = pm25ToAqi(point.pm25);
  state.nearestAqiHistory.push(aqiNow);
  if (state.nearestAqiHistory.length > 72) state.nearestAqiHistory.shift();

  const history = state.nearestAqiHistory;
  const tail = history.slice(-12);
  const weights = tail.map((_, i) => i + 1);
  const weighted = tail.reduce((sum, value, i) => sum + value * weights[i], 0);
  const weightSum = weights.reduce((sum, value) => sum + value, 0) || 1;
  const smooth = weighted / weightSum;

  const recentDeltas = history.slice(-10).map((value, i, arr) => (i === 0 ? 0 : value - arr[i - 1])).slice(1);
  const deltaMean = recentDeltas.length
    ? recentDeltas.reduce((sum, value) => sum + value, 0) / recentDeltas.length
    : 0;
  const volatility = recentDeltas.length
    ? Math.sqrt(recentDeltas.reduce((sum, value) => sum + (value - deltaMean) ** 2, 0) / recentDeltas.length)
    : 5;

  const slope = clamp(deltaMean * 1.2, -24, 24);
  const cycleAmp = clamp(7 + volatility * 0.9, 8, 34);
  const peakAmp = clamp(4 + volatility * 1.1, 6, 38);
  const wobblePattern = [0.2, -0.35, 0.55, -0.2, 0.4, -0.15];

  const forecastHours = [4, 8, 12, 16, 20, 24];
  const forecastAqi = forecastHours.map((hour, idx) => {
    const progress = hour / 24;
    const trend = slope * (hour / 4);
    const cycle = Math.sin(progress * Math.PI * 2 - Math.PI / 3) * cycleAmp;
    const peakMorning = Math.exp(-((hour - 8) ** 2) / 22) * peakAmp;
    const peakEvening = Math.exp(-((hour - 20) ** 2) / 18) * (peakAmp * 0.92);
    const wobble = wobblePattern[idx] * volatility;
    return Math.round(clamp(smooth + trend + cycle + peakMorning + peakEvening + wobble, 0, 500));
  });

  return {
    monitorName: point.name,
    aqiNow,
    forecastHours,
    forecastAqi,
    slope
  };
}

function svgEl(name, attrs = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", name);
  Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, String(value)));
  return node;
}

function renderForecastChart(payload) {
  const labels = ["Сейчас", ...payload.forecastHours.map((hour) => `+${hour}ч`)];
  const values = [payload.aqiNow, ...payload.forecastAqi];

  const width = 680;
  const height = 220;
  const padL = 42;
  const padR = 16;
  const padT = 16;
  const padB = 36;
  const chartW = width - padL - padR;
  const chartH = height - padT - padB;
  const minV = Math.max(0, Math.min(...values) - 15);
  const maxV = Math.min(500, Math.max(...values) + 15);
  const span = Math.max(4, maxV - minV);
  const x = (i) => padL + (chartW * i) / (values.length - 1);
  const y = (v) => padT + ((maxV - v) / span) * chartH;

  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${height}`, class: "chart-svg" });
  for (let i = 0; i <= 4; i += 1) {
    const yy = padT + (chartH * i) / 4;
    svg.appendChild(svgEl("line", { x1: padL, y1: yy, x2: width - padR, y2: yy, class: "chart-grid-line" }));
  }

  const pointsLine = values.map((value, i) => `${x(i)},${y(value)}`).join(" ");
  svg.appendChild(svgEl("polygon", { points: `${pointsLine} ${x(values.length - 1)},${height - padB} ${x(0)},${height - padB}`, class: "chart-area" }));
  svg.appendChild(svgEl("polyline", { points: pointsLine, class: "chart-line" }));

  values.forEach((value, i) => {
    svg.appendChild(svgEl("circle", { cx: x(i), cy: y(value), r: 4.5, class: "chart-point" }));
    const valueText = svgEl("text", { x: x(i), y: y(value) - 10, "text-anchor": "middle", class: "chart-value" });
    valueText.textContent = String(value);
    svg.appendChild(valueText);
    const label = svgEl("text", { x: x(i), y: height - 12, "text-anchor": "middle", class: "chart-label" });
    label.textContent = labels[i];
    svg.appendChild(label);
  });

  ui.chart.innerHTML = "";
  ui.chart.appendChild(svg);
}

function initMap() {
  if (leafletMap || !window.L) return;
  leafletMap = window.L.map(ui.map, {
    zoomControl: true,
    attributionControl: true,
    preferCanvas: true
  }).setView([DEFAULT.lat, DEFAULT.lon], 11);
  window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap"
  }).addTo(leafletMap);
  zonesLayer = window.L.layerGroup().addTo(leafletMap);
  markerLayer = window.L.layerGroup().addTo(leafletMap);
  userMarkerLayer = window.L.layerGroup().addTo(leafletMap);
}

function renderMap() {
  if (!window.L) {
    ui.map.innerHTML = "<div style='padding:14px;color:#47616a;'>Не удалось загрузить карту.</div>";
    return;
  }

  initMap();
  if (!leafletMap || !markerLayer || !zonesLayer) return;

  zonesLayer.clearLayers();
  markerLayer.clearLayers();
  userMarkerLayer.clearLayers();
  const bounds = [];

  const validPoints = points.filter((p) => Number.isFinite(p.lat) && Number.isFinite(p.lon));
  const Delaunay = window.d3 && window.d3.Delaunay;
  if (validPoints.length >= 3 && Delaunay) {
    const lons = validPoints.map((p) => p.lon);
    const lats = validPoints.map((p) => p.lat);
    const pad = 0.02;
    const xmin = Math.min(...lons) - pad;
    const ymin = Math.min(...lats) - pad;
    const xmax = Math.max(...lons) + pad;
    const ymax = Math.max(...lats) + pad;
    const delaunay = Delaunay.from(validPoints, (p) => p.lon, (p) => p.lat);
    const voronoi = delaunay.voronoi([xmin, ymin, xmax, ymax]);
    for (let i = 0; i < validPoints.length; i++) {
      const poly = Array.from(voronoi.cellPolygon(i));
      if (!poly || poly.length < 3) continue;
      const latLngs = poly.map(([lon, lat]) => [lat, lon]);
      const color = mapPmColor(validPoints[i].pm25);
      const zone = window.L.polygon(latLngs, {
        fillColor: color,
        fillOpacity: 0.42,
        weight: 1.5,
        color: color,
        opacity: 0.85
      });
      const pt = validPoints[i];
      zone.bindPopup(`<strong>${pt.name}</strong><br>PM2.5: ${pt.pm25.toFixed(1)}<br>AQI: ${pm25ToAqi(pt.pm25)}`);
      zonesLayer.addLayer(zone);
    }
  }

  points.forEach((point) => {
    if (!Number.isFinite(point.lat) || !Number.isFinite(point.lon)) return;
    bounds.push([point.lat, point.lon]);
    const marker = window.L.circleMarker([point.lat, point.lon], {
      radius: 10,
      color: mapPmColor(point.pm25),
      weight: 2,
      fillColor: mapPmColor(point.pm25),
      fillOpacity: 0.72
    });
    const observed = point.observedAt ? new Date(point.observedAt).toLocaleString("ru-RU") : "нет метки времени";
    marker.bindPopup(`<strong>${point.name}</strong><br>PM2.5: ${point.pm25.toFixed(1)}<br>AQI: ${pm25ToAqi(point.pm25)}<br>Измерение: ${observed}`);
    markerLayer.addLayer(marker);
  });

  if (state.userLocation) {
    const me = window.L.circleMarker([state.userLocation.lat, state.userLocation.lon], {
      radius: 7,
      color: "#101f2d",
      weight: 2,
      fillColor: "#7cd3ff",
      fillOpacity: 0.9
    });
    me.bindPopup("Ваше местоположение (GPS)");
    userMarkerLayer.addLayer(me);
  }

  const signature = `${state.providerMode}:${points.map((point) => point.id).sort().join("|")}`;
  if (bounds.length && signature !== state.mapSignature) {
    leafletMap.fitBounds(bounds, { padding: [24, 24], maxZoom: 13 });
    state.mapSignature = signature;
  }
}

function renderTable() {
  ui.rows.innerHTML = "";
  let highRisk = 0;

  [...points].sort((a, b) => b.pm25 - a.pm25).forEach((point) => {
    const risk = riskByProfile(point.pm25, state.profile, state.sensitivity);
    if (risk.key === "alert") highRisk += 1;
    const trend = trendText(point.pm25 - (point.prevPm25 ?? point.pm25));
    const row = document.createElement("tr");
    row.innerHTML = `<td>${point.name}</td><td>${point.pm25.toFixed(1)}</td><td>${pm25ToAqi(point.pm25)}</td><td><span class="risk-pill ${risk.className}">${risk.label}</span></td><td><span class="${trend.className}">${trend.label}</span></td>`;
    ui.rows.appendChild(row);
  });

  ui.highRiskCount.textContent = String(highRisk);
  ui.coverageCount.textContent = `из ${points.length} точек (${state.providerMode === "realtime" ? "OpenAQ" : "симуляция"})`;
}

function renderAlerts() {
  ui.alerts.innerHTML = "";
  if (!state.alerts.length) {
    const li = document.createElement("li");
    li.textContent = "Пока уведомлений нет. Отслеживается ближайший монитор.";
    ui.alerts.appendChild(li);
    return;
  }
  state.alerts.forEach((alert) => {
    const li = document.createElement("li");
    li.innerHTML = `<strong>${alert.risk} риск: ${alert.district}</strong><br>PM2.5: ${alert.pm25} | Группа: ${alert.profile}<br>${alert.recommendation}<span class="alert-time">${alert.time} • ${alert.channel}</span>`;
    ui.alerts.appendChild(li);
  });
}

function renderBadge() {
  if (!state.registration) {
    ui.badge.textContent = "Профиль: не задан — войдите или зарегистрируйтесь";
    return;
  }
  const profile = state.registration;
  const sensitivity = sensitivityMap[profile.sensitivity]?.label ?? "Средняя";
  ui.badge.textContent = `Профиль: ${profile.firstName} ${profile.lastName} (@${profile.username}) | ${profiles[profile.userGroup]} | Чувствительность: ${sensitivity}`;
}

function renderNav() {
  const loggedIn = !!state.registration;
  if (ui.registerOpenBtn) ui.registerOpenBtn.style.display = loggedIn ? "none" : "";
  if (ui.loginOpenBtn) ui.loginOpenBtn.style.display = loggedIn ? "none" : "";
  if (ui.logoutBtn) ui.logoutBtn.style.display = loggedIn ? "" : "none";
}

function renderAll() {
  const cityAqi = Math.round(points.reduce((sum, point) => sum + pm25ToAqi(point.pm25), 0) / Math.max(points.length, 1));
  const forecast = computeNearestMonitorForecast24h();

  renderNav();
  renderMap();
  renderTable();
  ui.cityAqi.textContent = String(cityAqi);
  ui.cityAqiLabel.textContent = `${levelFromAqi(cityAqi)} (${state.providerMode === "realtime" ? "данные OpenAQ" : "демо-данные"})`;

  renderForecastChart(forecast);
  ui.forecastTrend.textContent = `${forecast.forecastAqi[forecast.forecastAqi.length - 1]} AQI`;
  ui.forecastDirection.textContent = forecast.slope > 8
    ? "Тренд: ухудшение, стоит ограничить активность."
    : forecast.slope < -8
      ? "Тренд: улучшение, мониторинг продолжается."
      : "Тренд: фон близок к стабильному.";
  ui.forecastMonitorName.textContent = "Монитор: " + forecast.monitorName;
  if (ui.nearestMonitorLabel) {
    ui.nearestMonitorLabel.textContent = "AQI ближайшего монитора (" + forecast.monitorName + ")";
  }
  if (ui.forecastPanelTitle) {
    ui.forecastPanelTitle.textContent = "Прогноз AQI на 24 часа (" + forecast.monitorName + ")";
  }
  if (ui.forecastPanelSubtitle) {
    ui.forecastPanelSubtitle.textContent = "По ближайшему монитору (" + forecast.monitorName + "): сейчас, +4ч, +8ч, +12ч, +16ч, +20ч, +24ч";
  }

  const nearestMin = Math.min(forecast.aqiNow, ...forecast.forecastAqi);
  const nearestMax = Math.max(forecast.aqiNow, ...forecast.forecastAqi);
  const nearest24 = forecast.forecastAqi[forecast.forecastAqi.length - 1];
  ui.nearestAqiNow.textContent = String(forecast.aqiNow);
  ui.nearestAqiSummary.textContent = `+24ч: ${nearest24} | min: ${nearestMin} | max: ${nearestMax}`;

  renderAlerts();
  renderBadge();
  syncActionButton();
}

function syncActionButton() {
  // Data refreshes on server schedule (10 min) or when page loads; no manual refresh button
}

function formatUpdatedTime(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "--:--" : date.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
}

async function fetchRealtimeSnapshot() {
  const url = new URL(BACKEND.air, window.location.origin);
  url.searchParams.set("limit", "40");
  url.searchParams.set("radius", "25000");
  if (state.userLocation) {
    url.searchParams.set("lat", state.userLocation.lat.toFixed(5));
    url.searchParams.set("lon", state.userLocation.lon.toFixed(5));
  }
  const response = await fetch(url.toString(), { method: "GET", cache: "no-store" });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    throw new Error(String(data?.details || data?.error || `HTTP ${response.status}`));
  }
  return data;
}

function toRealtimePoints(snapshot) {
  const previous = new Map(points.map((point) => [point.id, point]));
  const mapped = (Array.isArray(snapshot?.points) ? snapshot.points : [])
    .map((raw) => {
      const id = String(raw?.id ?? "").trim();
      const name = String(raw?.name ?? "").trim();
      const pm25 = Number(raw?.pm25);
      const lat = Number(raw?.lat);
      const lon = Number(raw?.lon);
      if (!id || !name || !Number.isFinite(pm25) || pm25 < 0 || !Number.isFinite(lat) || !Number.isFinite(lon)) return null;
      const value = clamp(pm25, 2, 350);
      return {
        id,
        name,
        pm25: value,
        prevPm25: previous.get(id)?.pm25 ?? value,
        drift: 0.8,
        source: "realtime",
        observedAt: raw?.observedAt ?? null,
        lat,
        lon
      };
    })
    .filter(Boolean);

  if (mapped.length < 3) throw new Error("backend вернул слишком мало PM2.5 точек");
  return mapped;
}

function applyRealtimeSnapshot(snapshot) {
  if (state.providerMode !== "realtime") {
    state.nearestAqiHistory.length = 0;
    state.mapSignature = "";
  }
  points = toRealtimePoints(snapshot);
  state.providerMode = "realtime";
  const cacheNote = snapshot?.fallbackFromCache
    ? " Данные из кэша ближайшего района (OpenAQ временно недоступен)."
    : "";
  setStatus(
    `OpenAQ обновлен в ${formatUpdatedTime(snapshot?.updatedAt ?? new Date().toISOString())}. Точек: ${points.length}.${cacheNote}`,
    snapshot?.fallbackFromCache ? "warn" : "good"
  );
  evaluateAlerts();
  renderAll();
}

function fallbackToSimulation(message) {
  if (state.dataMode === "realtime") {
    points = buildFallbackPoints(state.userLocation);
    state.providerMode = "simulation";
    state.nearestAqiHistory.length = 0;
    state.mapSignature = "";
    evaluateAlerts();
    renderAll();
  }
  setStatus(message, "warn");
}

async function refreshRealtime(force = false) {
  if (state.dataMode !== "realtime" && !force) return;
  if (state.isFetching) return;
  state.isFetching = true;
  syncActionButton();
  setStatus("Загружаю OpenAQ через backend...", "neutral");
  try {
    applyRealtimeSnapshot(await fetchRealtimeSnapshot());
  } catch (err) {
    fallbackToSimulation(`OpenAQ/backend недоступен (${err instanceof Error ? err.message : "ошибка"}). Используется симуляция.`);
  } finally {
    state.isFetching = false;
    syncActionButton();
  }
}

function runSimulationStep() {
  const hour = new Date().getHours();
  const pressure = ((hour >= 7 && hour <= 10) || (hour >= 18 && hour <= 22)) ? 1.2 : (hour >= 23 || hour <= 5) ? 0.72 : 0.95;
  points.forEach((point) => {
    const prev = point.pm25;
    const noise = (Math.random() - 0.42) * 8.4;
    const wave = Math.sin(Date.now() / 150000 + point.lat) * 1.2;
    point.prevPm25 = prev;
    point.pm25 = clamp(prev + (point.drift ?? 0.9) * pressure + noise + wave, 8, 196);
  });
  evaluateAlerts();
  renderAll();
}

function setDataMode(mode) {
  state.dataMode = mode;
  [...ui.sourceSegment.querySelectorAll("button")].forEach((button) => button.classList.toggle("active", button.dataset.source === mode));
  if (mode === "simulation") {
    if (!points.length || points[0].source !== "simulation") {
      points = buildFallbackPoints(state.userLocation);
      state.nearestAqiHistory.length = 0;
      state.mapSignature = "";
    }
    state.providerMode = "simulation";
    setStatus("Режим симуляции включен.", "neutral");
    renderAll();
    return;
  }
  refreshRealtime(true);
}

function saveSession(profile) {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ profile }));
}

function loadSession() {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const profile = JSON.parse(raw)?.profile;
    return profile && typeof profile === "object" ? profile : null;
  } catch {
    return null;
  }
}

function clearSession() {
  window.localStorage.removeItem(STORAGE_KEY);
}

function applyProfile(profile) {
  state.registration = profile;
  state.profile = profile.userGroup;
  state.sensitivity = profile.sensitivity;
  if (profile.defaultLat != null && profile.defaultLon != null && Number.isFinite(profile.defaultLat) && Number.isFinite(profile.defaultLon)) {
    state.userLocation = { lat: profile.defaultLat, lon: profile.defaultLon };
  }
  renderBadge();
}

function modalMode(mode) {
  state.authMode = mode;
  const isLogin = mode === "login";
  const isEdit = mode === "edit";
  ui.title.textContent = isLogin ? "Вход" : isEdit ? "Редактирование профиля" : "Регистрация пользователя";
  ui.modeLabel.textContent = isLogin
    ? "Введите только логин и пароль."
    : isEdit
      ? "Для сохранения введите текущий пароль."
      : "Создайте аккаунт и задайте параметры.";
  ui.submit.textContent = isLogin ? "Войти" : isEdit ? "Сохранить изменения" : "Зарегистрироваться";

  [fields.firstName, fields.lastName, fields.group, fields.sensitivity].forEach((field) => {
    field.style.display = isLogin ? "none" : "";
  });
  if (ui.labelTelegramInterval) ui.labelTelegramInterval.style.display = isEdit ? "" : "none";
  if (ui.labelTelegramThreshold) ui.labelTelegramThreshold.style.display = isEdit ? "" : "none";
  ui.firstName.required = !isLogin;
  ui.lastName.required = !isLogin;
  ui.group.required = !isLogin;
  ui.sensitivity.required = !isLogin;
}

function openModal(mode, prefill = null, allowCancel = true) {
  modalMode(mode);
  const base = prefill || state.registration || {
    username: "",
    firstName: "",
    lastName: "",
    userGroup: state.profile,
    sensitivity: state.sensitivity
  };
  ui.username.value = base.username || "";
  ui.password.value = "";
  ui.firstName.value = base.firstName || "";
  ui.lastName.value = base.lastName || "";
  ui.group.value = base.userGroup || "general";
  ui.sensitivity.value = base.sensitivity || "medium";
  if (ui.intervalSelect) ui.intervalSelect.value = String(base.updateIntervalMinutes || 60);
  if (ui.thresholdCheck) ui.thresholdCheck.checked = !!base.alertOnlyWhenThreshold;
  ui.username.readOnly = mode === "edit";
  ui.username.style.opacity = mode === "edit" ? "0.75" : "1";
  ui.error.textContent = "";
  ui.cancel.style.display = allowCancel ? "inline-flex" : "none";
  if (ui.switchMode) {
    if (mode === "login") {
      ui.switchMode.innerHTML = 'Нет аккаунта? <button type="button" class="link-btn" data-switch-to="register">Зарегистрироваться</button>';
      ui.switchMode.style.display = "";
    } else if (mode === "register") {
      ui.switchMode.innerHTML = 'Уже есть аккаунт? <button type="button" class="link-btn" data-switch-to="login">Войти</button>';
      ui.switchMode.style.display = "";
    } else {
      ui.switchMode.style.display = "none";
    }
    ui.switchMode.querySelector("button")?.addEventListener("click", function () {
      openModal(this.dataset.switchTo === "login" ? "login" : "register", null, true);
    });
  }
  ui.modal.classList.remove("hidden");
  ui.modal.setAttribute("aria-hidden", "false");
  setTimeout(() => ui.username.focus(), 50);
}

function closeModal() {
  ui.modal.classList.add("hidden");
  ui.modal.setAttribute("aria-hidden", "true");
}

async function submitAuth(event) {
  event.preventDefault();
  const username = sanitizeUsername(ui.username.value);
  const password = String(ui.password.value || "");

  if (username.length < 3) {
    ui.error.textContent = "Логин минимум 3 символа.";
    return;
  }
  if (password.length < 8) {
    ui.error.textContent = "Пароль минимум 8 символов.";
    return;
  }

  try {
    if (state.authMode === "login") {
      const res = await postJson(BACKEND.login, { username, password });
      applyProfile(res.profile);
      saveSession(res.profile);
      closeModal();
      setStatus("Вход выполнен.", "good");
      renderAll();
      return;
    }

    const payload = {
      username,
      password,
      firstName: sanitizeName(ui.firstName.value),
      lastName: sanitizeName(ui.lastName.value),
      userGroup: ui.group.value,
      sensitivity: ui.sensitivity.value
    };
    if (state.authMode === "edit" && ui.intervalSelect) payload.updateIntervalMinutes = parseInt(ui.intervalSelect.value, 10);
    if (state.authMode === "edit" && ui.thresholdCheck) payload.alertOnlyWhenThreshold = ui.thresholdCheck.checked;

    if (!payload.firstName || !payload.lastName) {
      ui.error.textContent = "Введите имя и фамилию.";
      return;
    }

    const res = await postJson(state.authMode === "edit" ? BACKEND.profile : BACKEND.register, payload);
    applyProfile(res.profile);
    saveSession(res.profile);
    closeModal();
    setStatus(state.authMode === "edit" ? "Профиль обновлен." : "Регистрация завершена.", "good");
    if (state.channel === "push" && "Notification" in window && Notification.permission === "default") {
      await Notification.requestPermission();
    }
    renderAll();
  } catch (err) {
    ui.error.textContent = err instanceof Error ? err.message : "ошибка backend";
  }
}

function bindEvents() {
  ui.channelSegment.addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-channel]");
    if (!button) return;
    state.channel = button.dataset.channel;
    [...ui.channelSegment.querySelectorAll("button")].forEach((node) => node.classList.toggle("active", node === button));
    if (state.channel === "push" && "Notification" in window && Notification.permission === "default") {
      await Notification.requestPermission();
    }
    ui.lastAlertChannel.textContent = `Канал: ${state.channel === "push" ? "Push" : "Telegram"}`;
  });

  ui.sourceSegment.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-source]");
    if (button && button.dataset.source !== state.dataMode) {
      setDataMode(button.dataset.source);
    }
  });

  ui.editProfileBtn.addEventListener("click", () => {
    if (!state.registration) openModal("login", null, true);
    else openModal("edit", state.registration, true);
  });
  ui.registerOpenBtn.addEventListener("click", () => openModal("register", null, true));
  ui.loginOpenBtn.addEventListener("click", () => openModal("login", null, true));
  ui.logoutBtn.addEventListener("click", () => {
    clearSession();
    state.registration = null;
    state.profile = "general";
    state.sensitivity = "medium";
    renderAll();
    setStatus("Выход выполнен.", "neutral");
  });
  ui.form.addEventListener("submit", submitAuth);
  ui.cancel.addEventListener("click", () => {
    if (!state.registration && state.authMode !== "login") {
      ui.error.textContent = "Сначала выполните регистрацию или вход.";
      return;
    }
    closeModal();
  });
}

function requestLocation() {
  if (!("geolocation" in navigator)) {
    setStatus("GPS не поддерживается в браузере.", "warn");
    return;
  }
  navigator.geolocation.getCurrentPosition(
    (position) => {
      const params = new URLSearchParams(window.location.search);
      if (params.has("lat") && params.has("lon")) return;
      state.userLocation = {
        lat: position.coords.latitude,
        lon: position.coords.longitude,
        accuracy: position.coords.accuracy
      };
      if (state.providerMode === "simulation") {
        points = buildFallbackPoints(state.userLocation);
        state.mapSignature = "";
      }
      if (state.dataMode === "realtime") refreshRealtime(true);
      renderAll();
      setStatus("GPS локация обновлена. Используются ближайшие точки.", "good");
    },
    () => setStatus("GPS не доступен. Используется город по умолчанию.", "warn"),
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 300000 }
  );
}

async function loadTelegramBotConfig() {
  if (!ui.telegramBotBlock || !ui.telegramBotLink || !ui.telegramBotQr) return;
  try {
    const res = await fetch(BACKEND.config, { method: "GET", cache: "no-store" });
    const data = await res.json().catch(() => ({}));
    const username = data.telegramBotUsername && String(data.telegramBotUsername).trim();
    if (username) {
      const botUrl = `https://t.me/${username.replace(/^@/, "")}`;
      ui.telegramBotLink.href = botUrl;
      ui.telegramBotLink.textContent = `@${username.replace(/^@/, "")} — открыть в Telegram`;
      ui.telegramBotQr.src = `https://api.qrserver.com/v1/create-qr-code/?size=140x140&data=${encodeURIComponent(botUrl)}`;
    } else {
      ui.telegramBotLink.textContent = "Добавьте TELEGRAM_BOT_USERNAME в .env на сервере";
    }
  } catch (e) {
    ui.telegramBotLink.textContent = "Не удалось загрузить конфиг бота";
  }
}

async function initialize() {
  bindEvents();
  loadTelegramBotConfig();
  const session = loadSession();
  if (session) applyProfile(session);
  const params = new URLSearchParams(window.location.search);
  const urlLat = params.get("lat");
  const urlLon = params.get("lon");
  if (urlLat != null && urlLon != null) {
    const lat = parseFloat(urlLat);
    const lon = parseFloat(urlLon);
    if (Number.isFinite(lat) && Number.isFinite(lon)) state.userLocation = { lat, lon };
  }
  if (!state.userLocation) requestLocation();
  renderAll();
  syncActionButton();
  setInterval(() => {
    if (state.dataMode === "simulation" && state.simulationRunning) runSimulationStep();
  }, 3500);
  setInterval(() => {
    if (state.dataMode === "realtime") refreshRealtime();
  }, BACKEND.refreshMs);
  if (state.dataMode === "realtime") refreshRealtime(true);
}

void initialize();

