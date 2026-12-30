(() => {
  "use strict";

  const ICONS = {
    grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    store: '<path d="M3 9l1.5-5h15L21 9M3 9a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M5 11v9h14v-9M9 20v-5h6v5"/>',
    truck: '<path d="M1 5h14v12H1zM15 9h4l4 4v4h-8"/><circle cx="5.5" cy="17.5" r="2"/><circle cx="18.5" cy="17.5" r="2"/>',
    beef: '<circle cx="12" cy="12" r="9"/><path d="M8 12c1.5-3 6.5-3 8 0s-2 5-4 5-5.5-2-4-5z"/>',
    shop: '<path d="M4 21V8l8-5 8 5v13M4 13h16M9 21v-4h6v4"/>',
    users: '<circle cx="9" cy="7" r="4"/><path d="M2 21v-2a6 6 0 0 1 14 0v2M17 3.5a4 4 0 0 1 0 7M23 21v-2a5 5 0 0 0-3-4.5"/>',
    box: '<path d="M21 8l-9-5-9 5v8l9 5 9-5zM3 8l9 5 9-5M12 13v8"/>',
    factory: '<path d="M2 20V9l6 3V9l6 3V4h6v16zM6 16h2M12 16h2M18 16h.01"/>',
    co2: '<path d="M12 3v6M7 6l5 3 5-3M4 17a4 4 0 0 1 4-4h8a4 4 0 0 1 0 8H8a4 4 0 0 1-4-4z"/>',
    chart: '<path d="M3 3v18h18M7 15l4-4 3 3 5-6"/>',
    beer: '<path d="M6 3h11l-1 5H7L6 3zM7 8h9v12H7zM16 10h3a2 2 0 0 1 0 6h-3"/>',
    cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
    calc: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M8 6h8M8 11h.01M12 11h.01M16 11h.01M8 15h.01M12 15h.01M16 15h.01M8 19h.01M12 19h.01M16 19h.01"/>',
    people: '<circle cx="8" cy="8" r="3"/><circle cx="16" cy="8" r="3"/><path d="M2 20a6 6 0 0 1 12 0M12 20a6 6 0 0 1 10-4.5"/>',
    edit: '<path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
  };

  const SECTIONS_LIST = [
    ["overview", "Обзор компании", "grid"],
    ["retail", "Розничное направление", "store"],
    ["opt", "Опт", "truck"],
    ["meat", "Мясное производство", "beef"],
    ["sotka", "Сотка", "shop"],
    ["direct", "Прямые продажи (Гарченко)", "users"],
    ["suh", "Сухари", "box"],
    ["mnf", "Мануфактура", "factory"],
    ["co2", "Диоксид (углекислота)", "co2"],
    ["comm_opt", "Коммерция ОПТ", "chart"],
    ["kabaki", "HoReCa", "beer"],
    ["it", "ИТ — нарративный жанр", "cpu"],
    ["econ", "Экономисты", "calc"],
    ["hr", "Персонал", "people"],
  ];

  const DEFAULT_KABAKI = ["Точка 1", "Точка 2", "Точка 3"];
  const DEFAULT_HR_DIRECTIONS = [
    "Мануфактура", "Мясное производство", "Сухари", "Коммерция ОПТ",
    "Розница (СФМ)", "Сотка", "Прямые продажи", "Логистика", "HoReCa", "Администрация и ИТ",
  ];

  const STATUS_LABEL = {
    live: "Из 1С",
    partial: "1С + ручное / заглушки",
    manual: "Ручной ввод",
    stub: "Заглушка",
    error: "Ошибка",
  };

  const state = {
    user: null,
    csrf: "",
    allowed: null,
    canEdit: false,
    canManageUsers: false,
    meta: null,
    serverToday: null,
    sections: [],
    data: null,
    loading: false,
    view: (location.hash || "#overview").slice(1),
    preset: "month",
    sort: {},
    theme: localStorage.getItem("dash_theme") || "dark",
    autoTimer: null,
    modal: null,
  };

  const $ = (id) => document.getElementById(id);

  function icon(name, size = 17) {
    return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] || ICONS.grid}</svg>`;
  }

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function fmtNum(v, dec = 0) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return new Intl.NumberFormat("ru-RU", { minimumFractionDigits: dec, maximumFractionDigits: dec }).format(Number(v));
  }

  function fmtCell(v, fmt) {
    if (v === null || v === undefined || v === "" || Number.isNaN(Number(v))) return '<span class="muted">—</span>';
    const n = Number(v);
    switch (fmt) {
      case "money": return esc(fmtNum(n, Math.abs(n) < 100 && n % 1 !== 0 ? 2 : 0));
      case "pct": return esc(fmtNum(n, 1)) + "%";
      case "kg": return esc(fmtNum(n, Math.abs(n) < 1000 && n % 1 !== 0 ? 1 : 0));
      case "liters": return esc(fmtNum(n, Math.abs(n) < 10000 && n % 1 !== 0 ? 1 : 0));
      case "int": return esc(fmtNum(n, 0));
      case "num": return esc(fmtNum(n, 1));
      case "num2": return esc(fmtNum(n, 2));
      default: return esc(fmtNum(n, 0));
    }
  }

  function kpiDisplay(v, format, unit) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return { text: "—", unit: unit || "" };
    const n = Number(v);
    const a = Math.abs(n);
    switch (format) {
      case "money":
        if (a >= 1e9) return { text: fmtNum(n / 1e9, 2), unit: "млрд ₽" };
        if (a >= 1e6) return { text: fmtNum(n / 1e6, 2), unit: "млн ₽" };
        return { text: fmtNum(n, 0), unit: "₽" };
      case "kg":
        if (a >= 1000) return { text: fmtNum(n / 1000, 2), unit: "т" };
        return { text: fmtNum(n, 1), unit: unit || "кг" };
      case "liters":
        if (a >= 1e6) return { text: fmtNum(n / 1e6, 2), unit: "млн л" };
        if (a >= 1e5) return { text: fmtNum(n / 1000, 1), unit: "тыс. л" };
        return { text: fmtNum(n, 0), unit: unit || "л" };
      case "pct": return { text: fmtNum(n, 1), unit: "%" };
      case "int": return { text: fmtNum(n, 0), unit: unit || "шт" };
      default: return { text: fmtNum(n, a < 100 && n % 1 !== 0 ? 1 : 0), unit: unit || "" };
    }
  }

  function fullValueTitle(v, format, unit) {
    if (v === null || v === undefined) return "";
    return fmtCell(v, format || "num").replace(/<[^>]+>/g, "") + (unit && !["money", "kg", "liters"].includes(format) ? " " + unit : "");
  }

  function deltaHtml(k) {
    if (k.delta === null || k.delta === undefined || Number.isNaN(Number(k.delta))) return "";
    const d = Number(k.delta);
    const cls = d >= 0 ? "delta-pos" : "delta-neg";
    const arrow = d >= 0 ? "↑" : "↓";
    return `<div class="kpi-foot"><span class="delta ${cls}">${arrow} ${fmtNum(Math.abs(d), 1)}%</span><span class="delta-label">${esc(k.delta_label || "к прошлому месяцу")}</span></div>`;
  }

  function planBarHtml(k) {
    if (k.plan_pct === null || k.plan_pct === undefined || Number.isNaN(Number(k.plan_pct))) return "";
    const p = Number(k.plan_pct);
    const warn = p < 80 ? "warn" : "";
    return `<div class="progress-wrap" title="План: ${esc(fullValueTitle(k.plan, k.format))}">
      <div class="progress-head"><span>План: ${esc(fmtCell(k.plan, k.format).replace(/<[^>]+>/g, ""))}</span><b>${fmtNum(p, 1)}%</b></div>
      <div class="progress-track"><div class="progress-fill ${warn}" style="width:${Math.min(Math.max(p, 2), 100)}%"></div></div>
    </div>`;
  }

  function statusBadge(st) {
    return `<span class="badge badge-${esc(st || "stub")}">${esc(STATUS_LABEL[st] || st)}</span>`;
  }

  function applyTheme() {
    document.documentElement.dataset.theme = state.theme;
    $("themeBtn").innerHTML = state.theme === "dark"
      ? '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
      : '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>';
    localStorage.setItem("dash_theme", state.theme);
  }

  function todayStr() {
    if (state.serverToday) return state.serverToday;
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function isoShift(y, m, d) {
    return `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
  }

  function setPeriodFromPreset(preset) {
    state.preset = preset;
    $("periodPreset").value = preset;
    const t = todayStr();
    const [y, m] = t.split("-").map(Number);
    if (preset === "month") {
      $("dateFrom").value = isoShift(y, m, 1);
      $("dateTo").value = t;
    } else if (preset === "prev_month") {
      const py = m === 1 ? y - 1 : y;
      const pm = m === 1 ? 12 : m - 1;
      const lastDay = new Date(py, pm, 0).getDate();
      $("dateFrom").value = isoShift(py, pm, 1);
      $("dateTo").value = isoShift(py, pm, lastDay);
    }
    if (preset !== "custom") loadDashboard(false);
  }

  async function fetchJSON(url, opts) {
    opts = opts || {};
    const method = (opts.method || "GET").toUpperCase();
    const headers = Object.assign({}, opts.headers || {});
    if (method !== "GET" && state.csrf) headers["X-CSRF-Token"] = state.csrf;
    const r = await fetch(url, Object.assign({}, opts, { headers }));
    if (r.status === 401 && !url.startsWith("/api/auth/login")) {
      window.location.href = "/login";
      throw new Error("Требуется вход");
    }
    if (!r.ok) {
      let msg = `HTTP ${r.status}`;
      try { msg = (await r.json()).error || msg; } catch (_) {}
      throw new Error(msg);
    }
    return r.json();
  }

  async function loadDashboard(force) {
    if (state.loading) return;
    state.loading = true;
    $("loadingLine").classList.add("active");
    $("refreshIco").classList.add("spin");
    $("refreshBtn").disabled = true;
    if (!state.data) renderSkeleton();

    const from = $("dateFrom").value;
    const to = $("dateTo").value;
    try {
      const payload = await fetchJSON(`/api/dashboard?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}${force ? "&refresh=1" : ""}`);
      state.data = payload;
      state.meta = payload.meta;
      state.sections = payload.sections;
      if (!location.hash) history.replaceState(null, "", "#overview");
      renderNav();
      renderView();
      $("updatedAt").textContent = `Обновлено: ${state.meta.generated_at}${state.meta.cached ? " (из кэша)" : ""} · ${state.meta.days} дн.`;
    } catch (e) {
      toast("Не удалось загрузить данные: " + e.message, true);
      if (!state.data) $("content").innerHTML = `<div class="empty-note">Ошибка загрузки: ${esc(e.message)}<br><br><button class="btn" onclick="location.reload()">Повторить</button></div>`;
    } finally {
      state.loading = false;
      $("loadingLine").classList.remove("active");
      $("refreshIco").classList.remove("spin");
      $("refreshBtn").disabled = false;
    }
  }

  function renderSkeleton() {
    $("content").innerHTML = `<div class="kpi-grid">${Array.from({ length: 8 }, () => '<div class="skeleton"></div>').join("")}</div><div class="panels-grid">${Array.from({ length: 4 }, () => '<div class="skeleton" style="height:260px"></div>').join("")}</div>`;
    $("pageSubtitle").textContent = "Опрашиваем базы 1С — обычно это занимает 5–15 секунд…";
  }

  function navStatusDot(id) {
    const sec = state.sections.find((s) => s.id === id);
    return sec ? `<span class="dot dot-${esc(sec.status)}"></span>` : "";
  }

  function renderNav() {
    const visible = state.allowed ? SECTIONS_LIST.filter(([id]) => state.allowed.includes(id)) : SECTIONS_LIST;
    $("navList").innerHTML = visible.map(([id, title, ico]) => `
      <a class="nav-item ${state.view === id ? "active" : ""}" href="#${id}" data-nav="${id}" title="${esc(title)}">
        ${icon(ico)}<span class="nav-label">${esc(title)}</span>${navStatusDot(id)}
      </a>`).join("");
  }

  function renderKpiCard(k) {
    const d = kpiDisplay(k.value, k.format, k.unit);
    const clickable = state.canEdit && k.section && (k.value === null || k.plan === null || k.value === undefined);
    const hint = state.canEdit && (k.value === null || k.value === undefined) ? '<span class="kpi-edit-hint">Ввести →</span>' : "";
    return `<div class="kpi-card ${clickable ? "clickable" : ""}" ${clickable ? `data-kpi-sec="${esc(k.section)}"` : ""} title="${esc(fullValueTitle(k.value, k.format, k.unit))}${k.hint ? " · " + esc(k.hint) : ""}">
      <div class="kpi-label"><span>${esc(k.label)}</span>${hint}</div>
      <div class="kpi-value-row"><span class="kpi-value">${esc(d.text)}</span>${d.unit ? `<span class="kpi-unit">${esc(d.unit)}</span>` : ""}</div>
      <div class="kpi-sub">${esc(k.sub || "")}</div>
      ${planBarHtml(k)}
      ${deltaHtml(k)}
    </div>`;
  }

  function isPlanPctCol(col) {
    return col.key === "pct" || col.key.startsWith("plan_") && col.key.endsWith("pct");
  }

  function renderTable(tbl, tableId) {
    const st = state.sort[tableId] || { key: null, dir: -1 };
    let rows = (tbl.rows || []).slice();
    if (st.key) {
      const colDef = (tbl.columns || []).find((c) => c.key === st.key);
      rows.sort((a, b) => {
        const va = a[st.key], vb = b[st.key];
        if (va === null || va === undefined) return 1;
        if (vb === null || vb === undefined) return -1;
        if (colDef && colDef.kind === "text") return String(va).localeCompare(String(vb), "ru") * (st.dir === -1 ? -1 : 1);
        return (Number(va) - Number(vb)) * (st.dir === -1 ? -1 : 1);
      });
    }

    const barMax = tbl.bar_key
      ? Math.max(1e-9, ...rows.map((r) => Math.abs(Number(r[tbl.bar_key]) || 0)))
      : 1;

    const ths = (tbl.columns || []).map((c) => {
      const isNum = c.kind !== "text";
      const arrow = st.key === c.key ? (st.dir === -1 ? " ▾" : " ▴") : "";
      return `<th class="${isNum ? "num" : ""}" data-sort-key="${esc(c.key)}" data-table-id="${esc(tableId)}">${esc(c.label)}${arrow}</th>`;
    }).join("");

    const renderCells = (row, isTotal) => (tbl.columns || []).map((c) => {
      const v = row[c.key];
      const fmt = row[c.key + "_fmt"] || c.format || "num";
      if (c.kind === "text") return `<td><span class="cell-name">${v === null || v === undefined || v === "" ? '<span class="muted">—</span>' : esc(v)}</span></td>`;
      if (c.kind === "bar" && !isTotal) {
        const w = v === null || v === undefined ? 0 : Math.min(100, Math.max(v > 0 ? 1.5 : 0, Math.abs(Number(v)) / barMax * 100));
        return `<td class="num bar-td"><div class="bar-cell"><div class="bar-val">${fmtCell(v, fmt)}</div><div class="bar-track"><div class="bar-fill" style="width:${w}%"></div></div></div></td>`;
      }
      let inner = fmtCell(v, fmt);
      if (isPlanPctCol(c) && v !== null && v !== undefined && !isTotal) {
        const n = Number(v);
        const pcls = n >= 100 ? "pill-ok" : n >= 80 ? "pill-mid" : "pill-low";
        inner = `<span class="pill ${pcls}">${fmtNum(n, 1)}%</span>`;
      }
      return `<td class="num">${inner}</td>`;
    }).join("");

    const body = rows.length
      ? rows.map((r) => `<tr>${renderCells(r, false)}</tr>`).join("")
      : `<tr><td colspan="${(tbl.columns || []).length}" class="muted" style="text-align:center;padding:18px">Нет данных за выбранный период</td></tr>`;

    const foot = tbl.total ? `<tfoot><tr>${renderCells(tbl.total, true)}</tr></tfoot>` : "";

    return `<div class="panel">
      <div class="panel-head">
        <div class="panel-title">${esc(tbl.title)}</div>
        ${tbl.subtitle ? `<div class="panel-subtitle">${esc(tbl.subtitle)}</div>` : ""}
      </div>
      <div class="table-wrap"><table class="data-table"><thead><tr>${ths}</tr></thead><tbody>${body}</tbody>${foot}</table></div>
    </div>`;
  }

  function sectionHasManualFields(sec) {
    const e = sec.edit_spec || {};
    return !!((e.plans || []).length || (e.period_manual || []).length || (e.global_manual || []).length || (e.year_plans || []).length || (e.lists || []).length);
  }

  function renderStub(s, sectionId, sec) {
    let valHtml = "";
    if (s.manual_key !== undefined && s.manual_key !== null) {
      const v = s.manual_value;
      valHtml = `<div class="stub-val">${v === null || v === undefined ? '<span class="muted">—</span>' : fmtCell(v, s.manual_format || "int") + " " + esc(s.manual_unit || "")}</div>`;
    }
    return `<div class="stub-card">
      <div class="stub-top"><div class="stub-title">${esc(s.title)}</div><span class="badge badge-stub">${esc(s.badge || "Заглушка")}</span></div>
      ${valHtml}
      <div class="stub-text">${esc(s.text || "")}</div>
      ${sectionHasManualFields(sec) && state.canEdit ? `<div><button class="btn btn-sm" data-open-edit="${esc(sectionId)}">${icon("edit", 13)} Ввести / изменить данные</button></div>` : ""}
    </div>`;
  }

  function renderSection(sec) {
    const idxTables = sec.tables || [];
    const notes = sec.notes || [];
    return `
      <div class="section-head">
        <div class="section-head-top">
          <h2>${icon(sec.icon, 22)} ${esc(sec.title)}</h2>
          ${state.canEdit ? `<button class="btn btn-sm" data-open-edit="${esc(sec.id)}">${icon("edit", 13)} Планы и данные</button>` : ""}
        </div>
        <div class="section-meta">
          ${statusBadge(sec.status)}
          ${(sec.sources || []).length ? `<span class="sources-label">Источники:</span>` : ""}
          ${(sec.sources || []).map((s) => `<span class="chip">${esc(s)}</span>`).join("")}
        </div>
        ${notes.length ? `<details class="notes-box"><summary>Методика расчёта и пояснения (${notes.length})</summary><ul>${notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></details>` : ""}
      </div>
      ${(sec.kpis || []).length ? `<div class="kpi-grid">${sec.kpis.map(renderKpiCard).join("")}</div>` : ""}
      ${idxTables.length ? `<div class="panels-grid">${idxTables.map((t, i) => renderTable(t, `${sec.id}:${i}`)).join("")}</div>` : ""}
      ${(sec.stubs || []).length ? `<div class="stubs-grid">${sec.stubs.map((s) => renderStub(s, sec.id, sec)).join("")}</div>` : ""}
    `;
  }

  function renderOverview() {
    const byId = {};
    state.sections.forEach((s) => { byId[s.id] = s; });
    const pick = (sid, idx) => byId[sid] && byId[sid].kpis[idx] ? byId[sid].kpis[idx] : null;
    const heroPicks = [
      pick("retail", 0), pick("opt", 2), pick("opt", 3), pick("mnf", 1), pick("meat", 3), pick("sotka", 0),
    ].filter(Boolean);

    const liveCnt = state.sections.filter((s) => s.status === "live").length;
    const partCnt = state.sections.filter((s) => s.status === "partial" || s.status === "manual").length;
    const stubCnt = state.sections.filter((s) => s.status === "stub").length;
    const errCnt = state.sections.filter((s) => s.status === "error").length;

    return `
      <div class="banner">
        <div>
          <div class="banner-title">Сводка по направлениям группы за ${esc(state.meta.from.split("-").reverse().join("."))} — ${esc(state.meta.to.split("-").reverse().join("."))}</div>
          <div class="banner-text">Сравнение динамики — с ${esc(state.meta.prev_from.split("-").reverse().join("."))} — ${esc(state.meta.prev_to.split("-").reverse().join("."))} (те же дни прошлого месяца). Нажмите на карточку направления, чтобы открыть детализацию.</div>
        </div>
        <div class="banner-chips">
          <span class="chip"><span class="dot dot-live"></span>${liveCnt} полностью из 1С</span>
          <span class="chip"><span class="dot dot-partial"></span>${partCnt} 1С + ручное/заглушки</span>
          <span class="chip"><span class="dot dot-stub"></span>${stubCnt} заглушек</span>
          ${errCnt ? `<span class="chip" style="color:var(--red)">${errCnt} с ошибкой</span>` : ""}
        </div>
      </div>
      <div class="kpi-grid">${heroPicks.map((k) => {
        const copy = Object.assign({}, k, { section: null });
        return renderKpiCard(copy);
      }).join("")}</div>
      <div class="overview-grid">
        ${state.sections.map((sec) => `
          <div class="ov-card" data-open-section="${esc(sec.id)}">
            <div class="ov-head">
              <div class="ov-title">${icon(sec.icon, 18)}<span>${esc(sec.short)}</span></div>
              ${statusBadge(sec.status)}
            </div>
            <div class="ov-kpis">
              ${(sec.kpis || []).slice(0, 4).map((k) => {
                const d = kpiDisplay(k.value, k.format, k.unit);
                return `<div class="ov-kpi-row"><span class="ov-kpi-label">${esc(k.label)}</span><span class="ov-kpi-val" title="${esc(k.label)}: ${esc(d.text)} ${esc(d.unit)}">${esc(d.text)} <small style="font-weight:500;color:var(--muted)">${esc(d.unit)}</small></span></div>`;
              }).join("") || `<div class="muted" style="font-size:12px">Раздел-заглушка (с ручными заметками)</div>`}
            </div>
            <div class="ov-foot"><span>${esc((sec.sources || [])[0] || "Ручной ввод / заглушка")}</span><span class="ov-open">Открыть →</span></div>
          </div>`).join("")}
      </div>
    `;
  }

  function renderView() {
    if (!state.data) return;
    if (state.user && state.user.role === "section" && state.view !== state.user.section_id) {
      state.view = state.user.section_id;
      history.replaceState(null, "", "#" + state.view);
    }
    renderNav();
    closeSidebarMobile();
    if (state.view === "overview") {
      $("pageTitle").textContent = "Обзор компании";
      $("pageSubtitle").textContent = `Период: ${state.meta.from.split("-").reverse().join(".")} — ${state.meta.to.split("-").reverse().join(".")} · сравнение с аналогичным периодом прошлого месяца`;
      $("content").innerHTML = renderOverview();
    } else {
      const sec = state.sections.find((s) => s.id === state.view);
      if (!sec) {
        state.view = "overview";
        location.hash = "#overview";
        renderView();
        return;
      }
      $("pageTitle").textContent = sec.title;
      $("pageSubtitle").textContent = `Период: ${state.meta.from.split("-").reverse().join(".")} — ${state.meta.to.split("-").reverse().join(".")}`;
      $("content").innerHTML = renderSection(sec);
    }
  }

  function toast(msg, isErr = false) {
    const el = document.createElement("div");
    el.className = "toast" + (isErr ? " err" : "");
    el.textContent = msg;
    $("toastRoot").appendChild(el);
    setTimeout(() => { el.style.opacity = "0"; el.style.transition = "opacity .3s"; setTimeout(() => el.remove(), 350); }, 4500);
  }

  // ------------------------- Модальный редактор -------------------------

  function openModal(scope = "all") {
    if (!state.canEdit) { toast("Для вашей роли доступен только просмотр."); return; }
    if (state.user && state.user.role === "section") scope = state.user.section_id;
    const candidates = state.sections.filter((s) => scope === "all" || s.id === scope);
    const tabs = candidates.filter((s) => {
      const e = s.edit_spec || {};
      return (e.plans || []).length || (e.period_manual || []).length || (e.global_manual || []).length || (e.year_plans || []).length || (e.lists || []).length;
    });
    if (!tabs.length) {
      toast("У выбранного раздела нет полей ручного ввода.");
      return;
    }
    const month = state.meta ? state.meta.to.slice(0, 7) : todayStr().slice(0, 7);
    state.modal = {
      scope, tabs, activeTab: tabs[0].id, month,
      listBuffers: {}, dirtyList: false,
    };
    renderModalShell();
    loadModalValues(month);
  }

  function renderModalShell() {
    const m = state.modal;
    const scopeTitle = m.scope === "all" ? "Планы и ручные данные по всем разделам" : `Планы и данные: ${m.tabs[0].title}`;
    const showTabs = m.scope === "all" && m.tabs.length > 1;
    $("modalRoot").innerHTML = `
      <div class="modal-backdrop" id="modalBackdrop">
        <div class="modal" role="dialog" aria-modal="true">
          <div class="modal-head">
            <div>
              <h3>${esc(scopeTitle)}</h3>
              <div class="modal-sub">Планы хранятся помесячно. Пустое поле = значение не задано (на карточке будет «—»).</div>
            </div>
            <button class="icon-btn" id="modalClose" title="Закрыть">✕</button>
          </div>
          <div class="modal-toolbar">
            <label style="font-size:12.5px;color:var(--muted)">Редактируемый месяц планов и ручных данных:
              <input type="month" class="input" id="modalMonth" value="${esc(m.month)}" style="margin-left:6px">
            </label>
            <span style="font-size:11.5px;color:var(--muted)">Глобальные значения (машины, списки точек HoReCa и направлений) действуют на все периоды.</span>
          </div>
          ${showTabs ? `<div class="modal-tabs">${m.tabs.map((t) => `<button class="modal-tab ${t.id === m.activeTab ? "active" : ""}" data-tab-id="${esc(t.id)}">${esc(t.short)}</button>`).join("")}</div>` : ""}
          <div class="modal-body" id="modalBody"></div>
          <div class="modal-foot">
            <span style="font-size:11.5px;color:var(--muted);margin-right:auto" id="modalStatus">Загрузка сохранённых значений…</span>
            <button class="btn" id="modalCancel">Отмена</button>
            <button class="btn btn-primary" id="modalSave">Сохранить</button>
          </div>
        </div>
      </div>`;

    $("modalClose").onclick = closeModal;
    $("modalCancel").onclick = closeModal;
    $("modalBackdrop").onclick = (e) => { if (e.target === $("modalBackdrop")) closeModal(); };
    $("modalSave").onclick = saveModal;
    $("modalMonth").onchange = (e) => {
      if (!e.target.value || !/^\d{4}-\d{2}$/.test(e.target.value)) return;
      m.month = e.target.value;
      loadModalValues(m.month);
    };
    document.querySelectorAll(".modal-tab").forEach((btn) => {
      btn.onclick = () => {
        m.activeTab = btn.dataset.tabId;
        document.querySelectorAll(".modal-tab").forEach((b) => b.classList.toggle("active", b === btn));
        document.querySelectorAll("[data-tab-pane]").forEach((p) => {
          p.style.display = p.dataset.tabPane === m.activeTab ? "block" : "none";
        });
      };
    });
    renderModalBody();
  }

  function renderListEditor(listDef, currentValues) {
    const arr = currentValues.slice();
    return `<div class="form-card" data-list-card="${esc(listDef.key)}">
      <h4>${esc(listDef.label)}</h4>
      <div class="chips-editor" id="chips_${esc(listDef.key)}">
        ${arr.map((v, i) => `<span class="chip-tag">${esc(v)}<button type="button" data-rm-list="${esc(listDef.key)}" data-rm-idx="${i}" title="Удалить">×</button></span>`).join("")}
      </div>
      <div class="add-row">
        <input class="input" id="new_${esc(listDef.key)}" placeholder="Новое название (без символа «|»)">
        <button type="button" class="btn btn-sm" data-add-list="${esc(listDef.key)}">Добавить</button>
      </div>
      <div style="font-size:11px;color:var(--muted);margin-top:6px">После изменения списка и сохранения поля ввода для новых позиций появятся при следующем открытии окна.</div>
    </div>`;
  }

  function renderModalBody() {
    const m = state.modal;
    $("modalBody").innerHTML = m.tabs.map((sec) => {
      const e = sec.edit_spec || {};
      // Помечаем scope для каждого списка полей
      const plans = (e.plans || []).map((f) => Object.assign({}, f, { scope: "plan" }));
      const yplans = (e.year_plans || []).map((f) => Object.assign({}, f, { scope: "year_plan" }));
      const pman = (e.period_manual || []).map((f) => Object.assign({}, f, { scope: "period" }));
      const gman = (e.global_manual || []).map((f) => Object.assign({}, f, { scope: "global" }));

      return `<div data-tab-pane="${esc(sec.id)}" style="display:${sec.id === m.activeTab ? "block" : "none"}">
        ${(e.lists || []).map((ld) => renderListEditor(ld, m.listBuffers[ld.key] || [])).join("")}
        ${plans.length || yplans.length ? `<div class="form-card"><h4>Плановые показатели (${esc(m.month)})</h4><div class="fields-grid">${plans.concat(yplans).map((f) => `
          <div class="field"><label>${esc(f.label)}</label>
          <input class="input" aria-label="${esc(f.label)}" data-scope="${f.scope}" data-fkey="${esc(f.key)}" type="text" inputmode="decimal" placeholder="—"></div>`).join("")}</div></div>` : ""}
        ${pman.length ? `<div class="form-card"><h4>Ручные значения за период (${esc(m.month)})</h4><div class="fields-grid">${pman.map((f) => `
          <div class="field"><label>${esc(f.label)}</label>
          ${f.textarea || f.format === "text"
            ? `<textarea class="input" aria-label="${esc(f.label)}" data-scope="${f.scope}" data-fkey="${esc(f.key)}"></textarea>`
            : `<input class="input" aria-label="${esc(f.label)}" data-scope="${f.scope}" data-fkey="${esc(f.key)}" type="text" inputmode="decimal" placeholder="—">`}</div>`).join("")}</div></div>` : ""}
        ${gman.length ? `<div class="form-card"><h4>Общие значения (не зависят от месяца)</h4><div class="fields-grid">${gman.map((f) => `
          <div class="field"><label>${esc(f.label)}</label>
          <input class="input" aria-label="${esc(f.label)}" data-scope="${f.scope}" data-fkey="${esc(f.key)}" type="text" inputmode="decimal" placeholder="—"></div>`).join("")}</div></div>` : ""}
      </div>`;
    }).join("");

    bindListButtons();
  }

  function bindListButtons() {
    document.querySelectorAll("[data-rm-list]").forEach((b) => {
      b.onclick = () => {
        const key = b.dataset.rmList;
        const idx = Number(b.dataset.rmIdx);
        (state.modal.listBuffers[key] || []).splice(idx, 1);
        refreshListCard(key);
      };
    });
    document.querySelectorAll("[data-add-list]").forEach((b) => {
      b.onclick = () => addListItem(b.dataset.addList);
    });
    document.querySelectorAll("[data-list-card] input").forEach((inp) => {
      inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); addListItem(inp.id.replace("new_", "")); } };
    });
  }

  function addListItem(key) {
    const inp = $("new_" + key);
    if (!inp) return;
    const v = inp.value.trim().replace(/\|/g, "/");
    if (!v) return;
    const buf = state.modal.listBuffers[key] || (state.modal.listBuffers[key] = []);
    if (!buf.includes(v)) buf.push(v);
    state.modal.dirtyList = true;
    refreshListCard(key);
  }

  function refreshListCard(key) {
    const card = document.querySelector(`[data-list-card="${key}"]`);
    if (!card) return;
    const arr = state.modal.listBuffers[key] || [];
    card.querySelector(".chips-editor").innerHTML = arr.map((v, i) => `<span class="chip-tag">${esc(v)}<button type="button" data-rm-list="${esc(key)}" data-rm-idx="${i}">×</button></span>`).join("");
    bindListButtons();
  }

  async function loadModalValues(month) {
    try {
      const data = await fetchJSON(`/api/manual?month=${encodeURIComponent(month)}`);
      const m = state.modal;
      m.listBuffers.kabaki_list = (data.global_manual && data.global_manual.kabaki_list) || DEFAULT_KABAKI.slice();
      m.listBuffers.hr_directions = (data.global_manual && data.global_manual.hr_directions) || DEFAULT_HR_DIRECTIONS.slice();

      const maps = {
        plan: data.plans || {},
        year_plan: data.year_plans || {},
        period: data.period_manual || {},
        global: data.global_manual || {},
      };
      renderModalBody();
      // заполняем значения в перерисованных полях
      document.querySelectorAll("#modalBody [data-fkey]").forEach((inp) => {
        const sc = inp.dataset.scope;
        const k = inp.dataset.fkey;
        const val = maps[sc] ? maps[sc][k] : undefined;
        inp.value = val === undefined || val === null ? "" : String(val).replace(".", ",");
      });
      $("modalStatus").textContent = "Сохранённые значения загружены";
    } catch (e) {
      $("modalStatus").textContent = "Ошибка загрузки: " + e.message;
    }
  }

  async function saveModal() {
    const m = state.modal;
    const payload = { month: m.month, plans: {}, year_plans: {}, period_manual: {}, global_manual: {}, lists: {} };
    document.querySelectorAll("#modalBody [data-fkey]").forEach((inp) => {
      const v = inp.value.trim();
      const sc = inp.dataset.scope;
      const k = inp.dataset.fkey;
      if (sc === "plan") payload.plans[k] = v;
      else if (sc === "year_plan") payload.year_plans[k] = v;
      else if (sc === "period") payload.period_manual[k] = v;
      else if (sc === "global") payload.global_manual[k] = v;
    });
    if (m.listBuffers.kabaki_list && (m.tabs.some((t) => t.id === "kabaki") || m.scope === "all")) payload.lists.kabaki_list = m.listBuffers.kabaki_list;
    if (m.listBuffers.hr_directions && (m.tabs.some((t) => t.id === "hr") || m.scope === "all")) payload.lists.hr_directions = m.listBuffers.hr_directions;

    $("modalSave").disabled = true;
    $("modalStatus").textContent = "Сохранение…";
    try {
      await fetchJSON("/api/manual", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      closeModal();
      toast("Планы и ручные данные сохранены. Пересчитываю дашборд…");
      loadDashboard(false);
    } catch (e) {
      toast("Ошибка сохранения: " + e.message, true);
      $("modalSave").disabled = false;
      $("modalStatus").textContent = "Ошибка сохранения";
    }
  }

  function closeModal() {
    $("modalRoot").innerHTML = "";
    state.modal = null;
  }

  // ------------------------- Навигация и события -------------------------

  function closeSidebarMobile() {
    $("sidebar").classList.remove("open");
    $("sidebarBackdrop").classList.remove("open");
  }

  function bindEvents() {
    window.addEventListener("hashchange", () => {
      state.view = (location.hash || "#overview").slice(1);
      renderView();
    });
    $("burgerBtn").onclick = () => {
      $("sidebar").classList.toggle("open");
      $("sidebarBackdrop").classList.toggle("open");
    };
    $("sidebarBackdrop").onclick = closeSidebarMobile;
    $("navList").addEventListener("click", (e) => {
      if (e.target.closest("a")) closeSidebarMobile();
    });
    $("themeBtn").onclick = () => { state.theme = state.theme === "dark" ? "light" : "dark"; applyTheme(); };

    $("periodPreset").onchange = (e) => setPeriodFromPreset(e.target.value);
    $("dateFrom").onchange = () => { state.preset = "custom"; $("periodPreset").value = "custom"; loadDashboard(false); };
    $("dateTo").onchange = () => { state.preset = "custom"; $("periodPreset").value = "custom"; loadDashboard(false); };
    $("refreshBtn").onclick = () => loadDashboard(true);
    $("openPlansBtn").onclick = () => openModal(state.view === "overview" ? "all" : state.view);

    $("autoRefresh").onchange = (e) => {
      if (state.autoTimer) clearInterval(state.autoTimer);
      state.autoTimer = null;
      if (e.target.checked) state.autoTimer = setInterval(() => loadDashboard(false), 5 * 60 * 1000);
    };

    $("content").addEventListener("click", (e) => {
      const th = e.target.closest("[data-sort-key]");
      if (th) {
        const id = th.dataset.tableId;
        const key = th.dataset.sortKey;
        const cur = state.sort[id];
        state.sort[id] = { key, dir: cur && cur.key === key ? -cur.dir : -1 };
        renderView();
        return;
      }
      const secCard = e.target.closest("[data-open-section]");
      if (secCard) {
        location.hash = "#" + secCard.dataset.openSection;
        return;
      }
      const editBtn = e.target.closest("[data-open-edit]");
      if (editBtn) {
        openModal(editBtn.dataset.openEdit);
        return;
      }
      const kpiEl = e.target.closest("[data-kpi-sec]");
      if (kpiEl) openModal(kpiEl.dataset.kpiSec);
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { closeModal(); closeSidebarMobile(); }
    });
  }

  function renderAuthControls() {
    $("openPlansBtn").style.display = state.canEdit ? "" : "none";
    const u = state.user;
    if (!u) return;
    const secInfo = u.role === "section" ? ` · ${esc(u.section_title || u.section_id)}` : "";
    $("authControls").innerHTML = `
      <span class="user-chip" title="Вы вошли как ${esc(u.username)}"><span class="role-tag">${esc(u.role_label)}</span> <b>${esc(u.full_name || u.username)}</b>${secInfo}</span>
      ${state.canManageUsers ? `<button class="btn btn-sm" id="openUsersBtn" title="Управление пользователями и ролями">${icon("people", 15)} Пользователи</button>` : ""}
      <button class="btn btn-sm" id="logoutBtn" title="Выйти из дашборда">Выход</button>`;
    $("logoutBtn").onclick = async () => {
      try { await fetchJSON("/api/auth/logout", { method: "POST" }); } catch (_) {}
      window.location.href = "/login";
    };
    if (state.canManageUsers && $("openUsersBtn")) {
      $("openUsersBtn").onclick = () => openUsersModal();
    }
  }

  function genPwd() {
    const alpha = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
    let s = "";
    for (let i = 0; i < 10; i++) s += alpha[Math.floor(Math.random() * alpha.length)];
    return s;
  }

  function sectionOptions(selected, includeEmpty) {
    let html = includeEmpty ? '<option value="">— выберите раздел —</option>' : "";
    const realSecs = state.sections.length && state.user && state.user.role === "section"
      ? null
      : [["retail", "Розничное направление"], ["opt", "Опт"], ["meat", "Мясное производство"], ["sotka", "Сотка"],
         ["direct", "Прямые продажи"], ["suh", "Сухари"], ["mnf", "Мануфактура"], ["co2", "Диоксид"],
         ["comm_opt", "Коммерция ОПТ"], ["kabaki", "HoReCa"], ["it", "ИТ — нарративный жанр"], ["econ", "Экономисты"], ["hr", "Персонал"]];
    const list = realSecs || [];
    html += list.map(([id, t]) => `<option value="${esc(id)}" ${id === selected ? "selected" : ""}>${esc(t)}</option>`).join("");
    return html;
  }

  async function openUsersModal() {
    $("modalRoot").innerHTML = `
      <div class="modal-backdrop" id="modalBackdrop">
        <div class="modal" role="dialog" aria-modal="true" style="width:min(1120px,100%)">
          <div class="modal-head">
            <div><h3>Пользователи и роли</h3><div class="modal-sub">Админ — полный доступ и управление; Директор — просмотр всех разделов без ввода; Раздел — видит только свой раздел и вносит только его планы/данные.</div></div>
            <button class="icon-btn" id="modalClose">✕</button>
          </div>
          <div class="modal-body" id="usersModalBody">
            <div id="usersNotice"></div>
            <div class="form-card">
              <h4>Существующие пользователи</h4>
              <div class="users-table-wrap" id="usersTableWrap">Загрузка…</div>
            </div>
            <div class="form-card">
              <h4>Создать нового пользователя</h4>
              <div class="fields-grid">
                <div class="field"><label>Логин (латиница/цифры, от 3 симв.)</label><input class="input" id="nu_username" placeholder="например retail_msk"></div>
                <div class="field"><label>Имя / подпись</label><input class="input" id="nu_full_name" placeholder="Иванов И.И. — ОПТ"></div>
                <div class="field"><label>Роль</label><select class="input" id="nu_role"><option value="section">Раздел</option><option value="director">Директор</option><option value="admin">Админ</option></select></div>
                <div class="field"><label>Раздел (для роли «Раздел»)</label><select class="input" id="nu_section">${sectionOptions("", true)}</select></div>
                <div class="field"><label>Пароль (мин. 8 символов)</label><div class="add-row"><input class="input" id="nu_password" placeholder="Пароль"><button class="btn btn-sm" id="nu_genpwd" type="button">Случайный</button></div></div>
              </div>
              <div style="margin-top:12px"><button class="btn btn-primary" id="nu_create" type="button">Создать пользователя</button></div>
            </div>
          </div>
          <div class="modal-foot"><button class="btn" id="modalCancel">Закрыть</button></div>
        </div>
      </div>`;
    $("modalClose").onclick = closeModal;
    $("modalCancel").onclick = closeModal;
    $("modalBackdrop").onclick = (e) => { if (e.target === $("modalBackdrop")) closeModal(); };
    $("nu_role").onchange = () => { $("nu_section").disabled = $("nu_role").value !== "section"; };
    $("nu_section").disabled = false;
    $("nu_genpwd").onclick = () => { $("nu_password").value = genPwd(); };
    $("nu_password").value = genPwd();
    $("nu_create").onclick = createUserFromForm;
    await refreshUsersTable();
  }

  function showUsersNotice(html, isErr) {
    $("usersNotice").innerHTML = isErr
      ? `<div class="login-error">${esc(html)}</div>`
      : `<div class="cred-box">${html}</div>`;
  }

  async function refreshUsersTable() {
    try {
      const data = await fetchJSON("/api/users");
      const users = data.users || [];
      const allSec = [["retail", "Розничное направление"], ["opt", "Опт"], ["meat", "Мясное производство"], ["sotka", "Сотка"],
        ["direct", "Прямые продажи"], ["suh", "Сухари"], ["mnf", "Мануфактура"], ["co2", "Диоксид"],
        ["comm_opt", "Коммерция ОПТ"], ["kabaki", "HoReCa"], ["it", "ИТ — нарративный жанр"], ["econ", "Экономисты"], ["hr", "Персонал"]];
      const rowsHtml = users.map((u) => {
        const opts = `<option value="" ${u.section_id ? "" : "selected"}>—</option>` + allSec.map(([id, t]) => `<option value="${id}" ${u.section_id === id ? "selected" : ""}>${esc(t)}</option>`).join("");
        return `<tr data-user-row="${u.id}">
          <td><b>${esc(u.username)}</b></td>
          <td><input class="input u-full" value="${esc(u.full_name)}" placeholder="Имя"></td>
          <td><select class="input u-role">
            <option value="admin" ${u.role === "admin" ? "selected" : ""}>Админ</option>
            <option value="director" ${u.role === "director" ? "selected" : ""}>Директор</option>
            <option value="section" ${u.role === "section" ? "selected" : ""}>Раздел</option>
          </select></td>
          <td><select class="input u-sec" ${u.role !== "section" ? "disabled" : ""}>${opts}</select></td>
          <td><input class="input u-pwd" type="text" placeholder="не менять" autocomplete="off"></td>
          <td style="text-align:center"><input class="u-act" type="checkbox" ${u.active ? "checked" : ""} ${u.id === state.user.id ? "disabled title='Нельзя отключить себя'" : ""}></td>
          <td><button class="btn btn-sm" data-save-user="${u.id}" type="button">Сохранить</button></td>
        </tr>`;
      }).join("");
      $("usersTableWrap").innerHTML = `<table class="users-table"><thead><tr><th>Логин</th><th>Имя</th><th>Роль</th><th>Раздел</th><th>Новый пароль</th><th>Активен</th><th></th></tr></thead><tbody>${rowsHtml}</tbody></table>`;

      document.querySelectorAll("[data-user-row]").forEach((tr) => {
        const roleSel = tr.querySelector(".u-role");
        const secSel = tr.querySelector(".u-sec");
        roleSel.onchange = () => { secSel.disabled = roleSel.value !== "section"; };
        tr.querySelector("[data-save-user]").onclick = async () => {
          const btn = tr.querySelector("[data-save-user]");
          btn.disabled = true;
          try {
            const payload = {
              id: Number(tr.dataset.userRow),
              full_name: tr.querySelector(".u-full").value,
              role: roleSel.value,
              section_id: secSel.value,
              active: tr.querySelector(".u-act").checked,
              new_password: tr.querySelector(".u-pwd").value.trim(),
            };
            const res = await fetchJSON("/api/users", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
            if (res.updated.id === state.user.id) { window.location.reload(); return; }
            showUsersNotice(`Пользователь <b>${esc(res.updated.username)}</b> обновлён.`);
            await refreshUsersTable();
          } catch (e) {
            showUsersNotice(e.message, true);
          } finally {
            btn.disabled = false;
          }
        };
      });
    } catch (e) {
      $("usersTableWrap").innerHTML = `<div class="login-error">${esc(e.message)}</div>`;
    }
  }

  async function createUserFromForm() {
    const payload = {
      username: $("nu_username").value.trim(),
      full_name: $("nu_full_name").value.trim(),
      role: $("nu_role").value,
      section_id: $("nu_section").value,
      password: $("nu_password").value,
    };
    try {
      const res = await fetchJSON("/api/users", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      showUsersNotice(`Создан пользователь: логин <b>${esc(payload.username)}</b>, пароль <b style="user-select:all">${esc(payload.password)}</b> — передайте ему эти данные.`);
      $("nu_username").value = "";
      $("nu_full_name").value = "";
      $("nu_password").value = genPwd();
      await refreshUsersTable();
    } catch (e) {
      showUsersNotice(e.message, true);
    }
  }

  async function init() {
    applyTheme();
    try {
      const me = await fetchJSON("/api/auth/me");
      state.user = me.user;
      state.csrf = me.csrf_token;
      state.allowed = me.allowed_sections;
      state.canEdit = me.can_edit_manual;
      state.canManageUsers = me.can_manage_users;
    } catch (_) {
      window.location.href = "/login";
      return;
    }
    if (state.user.role === "section") {
      state.view = state.user.section_id;
      history.replaceState(null, "", "#" + state.view);
    }
    bindEvents();
    renderAuthControls();
    renderNav();
    try {
      const meta = await fetchJSON("/api/meta");
      state.serverToday = meta.today;
    } catch (_) {}
    setPeriodFromPreset("month");
  }

  init();
})();
