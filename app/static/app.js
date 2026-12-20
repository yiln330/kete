const state = {
  lang: localStorage.getItem("kete-lang") || "en",
  searches: [],
  results: [],
  favorites: [],
  settings: null,
  crimeStatus: null,
  transitStatus: null,
  messages: [],
  searchId: Number(localStorage.getItem("kete-thread-id") || 0) || null,
  newThread: false,
  view: "chat",
  busy: false,
  runningSearchId: null,
  runProgress: { running: false, percent: 0, stage: "", detail: "" },
  chatBusy: false,
  chatDraft: "",
  settingsDirty: false,
  openId: null,
  activeCardId: null,
  filters: {
    sort: (() => {
      const s = localStorage.getItem("kete-sort") || "fetched";
      return s === "newest" ? "fetched" : s;
    })(),
    sort2: (() => {
      const s = localStorage.getItem("kete-sort2") || "";
      return s === "newest" ? "" : s;
    })(),
    onlyNew: false,
    includeRejected: false,
    q: "",
  },
  page: 1,
  pageSize: 25,
  compare: new Set(JSON.parse(localStorage.getItem("kete-compare") || "[]")),
  dismissed: new Set(JSON.parse(localStorage.getItem("kete-dismissed") || "[]")),
};

const $ = (sel) => document.querySelector(sel);
const main = $("#main");

function t(key) {
  const pack = window.KETE_I18N[state.lang] || window.KETE_I18N.en;
  return pack[key] || window.KETE_I18N.en[key] || key;
}

function h(tag, attrs, kids) {
  const node = document.createElement(tag);
  attrs = attrs || {};
  Object.entries(attrs).forEach(([key, value]) => {
    if (value == null || value === false) return;
    if (key === "class") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  });
  for (const kid of [].concat(kids || [])) {
    if (kid == null || kid === false) continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

function toast(text) {
  const node = $("#toast");
  node.textContent = text;
  node.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => node.classList.remove("show"), 3500);
}

async function api(path, options) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options && options.headers) },
    ...options,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail || detail;
    } catch (_err) {
      /* ignore */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  if (response.status === 204) return null;
  const type = response.headers.get("content-type") || "";
  if (type.includes("application/json")) return response.json();
  return response;
}

function money(value) {
  if (value == null) return "—";
  return "$" + Number(value).toLocaleString(undefined, { maximumFractionDigits: 0 });
}

function when(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function applyI18n() {
  document.documentElement.lang = state.lang === "zh-Hant" ? "zh-Hant" : "en";
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = t(node.getAttribute("data-i18n"));
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((node) => {
    node.setAttribute("placeholder", t(node.getAttribute("data-i18n-placeholder")));
  });
  const navView = state.view === "compare" ? "favorites" : (state.view === "results" ? "chat" : state.view);
  document.querySelectorAll("[data-nav]").forEach((node) => {
    node.classList.toggle("active", node.dataset.nav === navView);
  });
  const topTitle = $("#topbar-title");
  if (topTitle) {
    const titleKey = { chat: "navChat", results: "navResults", favorites: "navFavorites", compare: "compare", settings: "navSettings" }[state.view] || "navChat";
    topTitle.textContent = t(titleKey);
  }
  updateBadges();
}

function updateBadges() {
  const search = activeSearch();
  const resBadge = $("#results-badge");
  if (resBadge) {
    const newCount = search ? Number(search.new_count || 0) : 0;
    if (newCount > 0) {
      resBadge.textContent = String(newCount);
      resBadge.className = "nav-badge show clay";
    } else if (state.results.length > 0) {
      resBadge.textContent = String(state.results.length);
      resBadge.className = "nav-badge show";
    } else {
      resBadge.className = "nav-badge";
    }
  }
  const favBadge = $("#favorites-badge");
  if (favBadge) {
    if (state.favorites.length > 0) {
      favBadge.textContent = String(state.favorites.length);
      favBadge.className = "nav-badge show";
    } else {
      favBadge.className = "nav-badge";
    }
  }
}

function activeSearch() {
  if (state.newThread) return null;
  if (state.searchId) {
    const found = state.searches.find((item) => item.id === state.searchId);
    if (found) return found;
  }
  return state.searches[0] || null;
}

function parseRoute() {
  const hash = (location.hash || "#/chat").replace(/^#/, "");
  const parts = hash.split("/").filter(Boolean);
  let view = parts[0] || "chat";
  if (view === "searches") {
    if (parts[1]) state.searchId = Number(parts[1]);
    view = "results";
  }
  if (!["chat", "results", "favorites", "settings", "compare"].includes(view)) view = "chat";
  state.view = view;
}

async function refresh() {
  try {
    const searches = await api("/api/searches");
    state.searches = searches;
    if (!state.newThread) {
      const current = activeSearch();
      state.searchId = current ? current.id : null;
      if (state.searchId) localStorage.setItem("kete-thread-id", String(state.searchId));
    }
    const sidParam = state.searchId && !state.newThread ? `?search_id=${state.searchId}` : "";
    const [favorites, messages, settings, crimeStatus, transitStatus] = await Promise.all([
      api(`/api/favorites${sidParam}`),
      state.newThread ? Promise.resolve([]) : api(`/api/chat${sidParam}`),
      api("/api/settings"),
      api("/api/crime/status"),
      api("/api/transit/status"),
    ]);
    state.favorites = favorites;
    state.messages = messages;
    state.settings = settings;
    state.crimeStatus = crimeStatus;
    state.transitStatus = transitStatus;
    if (state.searchId && !state.newThread && state.view === "results") {
      await loadResults();
    } else if (state.newThread) {
      state.results = [];
    }
    render();
  } catch (err) {
    main.classList.remove("chat-mode");
    main.replaceChildren(h("div", { class: "panel" }, [h("h1", {}, t("loadError")), h("p", {}, err.message)]));
  }
}

async function loadResults() {
  const current = activeSearch();
  if (!current) {
    state.results = [];
    return;
  }
  const params = new URLSearchParams({
    sort: state.filters.sort,
    sort2: state.filters.sort2 || "",
    only_new: String(state.filters.onlyNew),
    include_rejected: String(state.filters.includeRejected),
    q: state.filters.q || "",
  });
  state.results = await api(`/api/searches/${current.id}/results?${params}`);
}

function mount(node, kids) {
  node.replaceChildren(...kids.filter((kid) => kid != null && kid !== false));
}

function sourceName(source) {
  if (source === "trademe") return "Trade Me";
  if (source === "realestate") return "realestate.co.nz";
  return source || "";
}

function stageLabel(status) {
  const key = {
    not_needed: "stageNone",
    pass: "stagePass",
    fail: "stageFail",
    skipped_budget: "stageBudget",
    skipped_no_provider: "stageNoModel",
    error: "stageError",
  }[status];
  return key ? t(key) : (status || "—");
}

function render() {
  applyI18n();
  const verEl = $("#app-version");
  if (verEl && state.settings && state.settings.app_version) {
    const v = String(state.settings.app_version).replace(/^v/i, "");
    verEl.textContent = `Kete v${v}`;
  }
  renderSidebarThreads();
  renderSidebarCriteria();
  main.classList.toggle("chat-mode", state.view === "chat");
  if (state.view === "chat") renderChat();
  else if (state.view === "results") renderResults();
  else if (state.view === "favorites") renderFavorites();
  else if (state.view === "settings") renderSettings();
  else if (state.view === "compare") renderCompare();
}

function threadTooltip(item) {
  const c = item.criteria || {};
  const lines = [item.name || ""];
  const parts = [];
  if (c.areas && c.areas.length) parts.push(`Area: ${c.areas.join(", ")}`);
  if (c.excluded_areas && c.excluded_areas.length) parts.push(`Exclude: ${c.excluded_areas.join(", ")}`);
  if (c.budget_min_weekly && c.budget_max_weekly) {
    parts.push(`Rent: $${c.budget_min_weekly}–$${c.budget_max_weekly}/week`);
  } else if (c.budget_max_weekly) {
    parts.push(`Rent: ≤ $${c.budget_max_weekly}/week`);
  } else if (c.budget_min_weekly) {
    parts.push(`Rent: ≥ $${c.budget_min_weekly}/week`);
  }
  const rooms = [];
  if (c.bedrooms_min != null) rooms.push(`${c.bedrooms_min}+ bed`);
  if (c.bedrooms_max != null) rooms.push(`≤${c.bedrooms_max} bed`);
  if (c.bathrooms_min != null) rooms.push(`${c.bathrooms_min}+ bath`);
  if (c.parking_min != null && c.parking_min > 0) rooms.push(`${c.parking_min}+ park`);
  if (rooms.length) parts.push(rooms.join(" · "));
  if (c.commute_destination && c.commute_max_minutes) {
    parts.push(`Commute: ≤ ${c.commute_max_minutes} min (${c.commute_mode || "transit"}) → ${c.commute_destination}`);
  }
  if (c.flood_risk_preference && c.flood_risk_preference !== "any") {
    parts.push(`Flood: ${c.flood_risk_preference}`);
  }
  if (c.safety_min_score != null) {
    parts.push(`Safety: ≥ ${c.safety_min_score}/5`);
  }
  if (c.subjective_notes && c.subjective_notes.trim()) {
    parts.push(`Notes: ${c.subjective_notes.trim()}`);
  }
  return [...lines, ...parts].filter(Boolean).join("\n");
}

function threadDisplayName(item) {
  const base = (item.name || "").trim();
  const c = item.criteria || {};
  if (base.includes("$")) return base;
  const bmin = c.budget_min_weekly;
  const bmax = c.budget_max_weekly;
  let money = "";
  if (bmin && bmax) money = `$${bmin}-${bmax}`;
  else if (bmax) money = `≤$${bmax}`;
  else if (bmin) money = `≥$${bmin}`;
  return money ? (base ? `${money} · ${base}` : money) : base;
}

function renderSidebarThreads() {
  const box = $("#sidebar-threads");
  if (!box) return;
  const active = activeSearch();
  const list = state.searches.map((item) => {
    const tip = threadTooltip(item);
    const label = threadDisplayName(item);
    return h(
      "div",
      {
        class: `thread-item${active && active.id === item.id ? " active" : ""}`,
        title: tip,
        onclick: () => selectThread(item.id),
      },
      [
        h("span", { class: "thread-name", title: tip }, label),
        (item.total_count || item.new_count)
          ? h("span", { class: "nav-badge show" }, String(item.total_count ?? item.new_count))
          : null,
        h(
          "button",
          {
            type: "button",
            class: "thread-del",
            title: t("delete"),
            onclick: (event) => {
              event.stopPropagation();
              deleteThread(item.id);
            },
          },
          "×"
        ),
      ]
    );
  });
  mount(box, [
    h("div", { class: "sidebar-threads-head" }, [
      h("span", { class: "sidebar-criteria-title" }, t("threadsTitle")),
    ]),
    list.length ? h("div", { class: "sidebar-threads-list" }, list) : null,
  ]);
}

function confirmLeaveSettings(onLeave) {
  if (state.view !== "settings" || !state.settingsDirty) {
    return onLeave();
  }
  openConfirmDialog(
    "Unsaved changes",
    "You have unsaved changes in Settings. Leave without saving?",
    "Leave",
    async () => {
      state.settingsDirty = false;
      await onLeave();
    }
  );
}

async function selectThread(id) {
  confirmLeaveSettings(async () => {
    state.newThread = false;
    state.searchId = id;
    localStorage.setItem("kete-thread-id", String(id));
    if (state.view !== "chat") {
      state.view = "chat";
      location.hash = "#/chat";
    }
    await refresh();
  });
}

function startNewThread() {
  confirmLeaveSettings(() => {
    state.newThread = true;
    state.messages = [];
    state.results = [];
    if (state.view !== "chat") {
      location.hash = "#/chat";
      state.view = "chat";
    }
    render();
  });
}

function openConfirmDialog(title, message, confirmLabel, onConfirm) {
  const dialog = $("#search-dialog");
  dialog.classList.add("confirm-modal");
  const close = () => {
    dialog.classList.remove("confirm-modal");
    dialog.close();
  };
  dialog.replaceChildren(
    h("div", { style: "display:flex;flex-direction:column;gap:14px" }, [
      h("h2", { style: "margin:0" }, title),
      h("p", { class: "muted", style: "margin:0" }, message),
      h("div", { class: "row", style: "justify-content:flex-end;margin-top:4px" }, [
        h("button", { type: "button", class: "ghost", onclick: close }, t("cancel")),
        h(
          "button",
          {
            type: "button",
            class: "danger",
            onclick: async () => {
              close();
              await onConfirm();
            },
          },
          confirmLabel
        ),
      ]),
    ])
  );
  dialog.showModal();
}

function deleteThread(id) {
  const item = state.searches.find((s) => s.id === id);
  const title = state.lang === "zh-Hant" ? "刪除對話" : "Delete chat";
  const msg = item ? `${t("deleteChatConfirm")} (${item.name})` : t("deleteChatConfirm");
  openConfirmDialog(title, msg, t("delete"), async () => {
    await api(`/api/searches/${id}`, { method: "DELETE" });
    if (state.searchId === id) {
      state.searchId = null;
      localStorage.removeItem("kete-thread-id");
    }
    await refresh();
  });
}

function runButtonContent(searchId, idleLabel) {
  if (!state.busy) return [idleLabel || t("searchNow")];
  if (state.runningSearchId === searchId) {
    if (state.runningMode === "refilter") return [idleLabel || t("searchNow")];
    return [h("span", { class: "spinner", "aria-hidden": "true" }), t("running")];
  }
  return [t("otherSearchRunningBtn")];
}

function refilterButtonContent(searchId) {
  if (state.busy && state.runningSearchId === searchId && state.runningMode === "refilter") {
    return [h("span", { class: "spinner", "aria-hidden": "true" }), state.lang === "zh-Hant" ? "重篩中…" : "Filtering…"];
  }
  return [t("refilter")];
}

function stopButton(searchId) {
  if (!state.busy || state.runningSearchId !== searchId) return null;
  return h(
    "button",
    {
      type: "button",
      class: "ghost stop-btn",
      onclick: () => stopSearch(),
    },
    "Stop"
  );
}

async function stopSearch() {
  document.querySelectorAll(".stop-btn").forEach((btn) => {
    btn.disabled = true;
    btn.textContent = "Stopping…";
  });
  document.querySelectorAll(".progress-label").forEach((el) => {
    el.textContent = "Stopping…";
  });
  try {
    await api("/api/searches/cancel", { method: "POST" });
  } catch (err) {
    toast(err.message);
  }
}

function progressBox(searchId) {
  if (!state.busy) return null;
  if (state.runningSearchId !== searchId) {
    return h("p", { class: "meta", style: "margin:4px 0" }, t("otherSearchRunning"));
  }
  const pct = Math.max(8, Number(state.runProgress.percent || 8));
  const detail = state.runProgress.detail || t("running");
  return h("div", { class: "progress-box" }, [
    h("div", { class: "progress-head" }, [
      h("span", { class: "progress-label" }, detail),
      h("span", { class: "progress-pct" }, `${pct}%`),
    ]),
    h("div", { class: "progress-track" }, [
      h("div", { class: "progress-fill", style: `width:${pct}%` }),
    ]),
  ]);
}

function syncProgressDom() {
  const pct = Math.max(8, Number(state.runProgress.percent || 8));
  const detail = state.runProgress.detail || t("running");
  document.querySelectorAll(".progress-label").forEach((el) => { el.textContent = detail; });
  document.querySelectorAll(".progress-pct").forEach((el) => { el.textContent = `${pct}%`; });
  document.querySelectorAll(".progress-fill").forEach((el) => { el.style.width = `${pct}%`; });
}

function renderSidebarCriteria() {
  const box = $("#right-criteria");
  const layout = $(".app-layout");
  if (!box) return;
  const search = activeSearch();
  const show = Boolean(search && state.view === "chat");
  if (layout) layout.classList.toggle("has-right-rail", show);
  if (!show) {
    box.classList.remove("show");
    box.replaceChildren();
    return;
  }
  box.classList.add("show");
  const criteria = search.criteria || {};
  const chips = chipsFor(criteria, { excludeNotes: true });
  const notes = (criteria.subjective_notes || "").trim();
  mount(box, [
    h("div", { class: "sidebar-criteria-head" }, [
      h("span", { class: "sidebar-criteria-title" }, t("currentCriteria")),
      h("button", { type: "button", class: "ghost sm", onclick: () => openSearchDialog(search) }, t("edit")),
    ]),
    chips.length ? h("div", { class: "chips" }, chips) : h("p", { class: "meta" }, search.name),
    notes ? h("div", { class: "criteria-note" }, notes) : null,
    progressBox(search.id),
    h("div", { class: "sidebar-criteria-actions" }, [
      h("button", { type: "button", onclick: () => runSearch(search.id, "run"), disabled: state.busy }, runButtonContent(search.id, t("searchNow"))),
      h("button", { type: "button", class: "ghost", title: t("refilterTip"), onclick: () => runSearch(search.id, "refilter"), disabled: state.busy }, refilterButtonContent(search.id)),
      stopButton(search.id),
      h(
        "a",
        { class: "button ghost", href: "#/results" },
        (() => {
          const total = search.total_count != null ? search.total_count : (search.new_count || 0);
          const unseen = search.new_count || 0;
          if (!total) return t("viewResults");
          if (unseen > 0) return `${t("viewResults")} (${total} · ${unseen} new)`;
          return `${t("viewResults")} (${total})`;
        })()
      ),
    ]),
  ]);
}

function renderChat() {
  const visibleMessages = state.messages.filter((item) => item.role !== "tool");

  let streamKids;
  if (visibleMessages.length === 0 && !state.chatBusy) {
    const starterItems = [
      {
        title: state.lang === "zh-Hant" ? "奧克蘭市中心周邊" : "Central Auckland",
        text: t("prompt2"),
        icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V19h14V9.5"/></svg>',
      },
      {
        title: state.lang === "zh-Hant" ? "英文條件範例" : "Ponsonby & Grey Lynn",
        text: t("prompt1"),
        icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/></svg>',
      },
      {
        title: state.lang === "zh-Hant" ? "北岸避開淹水區" : "North Shore · Low flood",
        text: t("prompt3"),
        icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
      },
      {
        title: state.lang === "zh-Hant" ? "預算與車位優先" : "Budget & Parking",
        text: state.lang === "zh-Hant"
          ? "奧克蘭一房或兩房，每週 600 以內，需要一個停車位"
          : "1–2 bedrooms in Auckland under $600 a week with 1 car park",
        icon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18"/></svg>',
      },
    ];
    const starterCards = starterItems.map((item) => {
      const banner = h("div", { class: "starter-banner" });
      banner.innerHTML = item.icon;
      return h("button", { type: "button", class: "starter-card", onclick: () => submitChat(item.text) }, [
        banner,
        h("div", { class: "starter-body" }, [
          h("strong", {}, item.title),
          h("span", {}, item.text),
        ]),
      ]);
    });
    streamKids = [
      h("div", { class: "chat-welcome" }, [
        h("p", { class: "eyebrow" }, state.lang === "zh-Hant" ? "開始找房" : "Getting Started"),
        h("h1", {}, t("chatWelcomeTitle")),
        h("p", {}, t("chatWelcomeLead")),
        h("div", { class: "starter-grid" }, starterCards),
      ]),
    ];
  } else {
    streamKids = visibleMessages.map((item) =>
      h("div", { class: `msg-row ${item.role}` }, [
        h("div", { class: `bubble ${item.role}` }, item.content),
      ])
    );
    if (state.chatBusy) {
      streamKids.push(
        h("div", { class: "msg-row assistant" }, [
          h("div", { class: "bubble assistant thinking" }, t("thinking")),
        ])
      );
    }
  }

  const stream = h("div", { class: "chat-stream", id: "chat-stream" }, streamKids);

  const textarea = h("textarea", {
    id: "chat-input",
    rows: "2",
    placeholder: t("chatPlaceholder"),
    disabled: state.chatBusy ? "disabled" : null,
    oninput: (event) => {
      state.chatDraft = event.target.value;
    },
    onkeydown: (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        submitChat(textarea.value);
      }
    },
  });
  textarea.value = state.chatDraft;

  const composer = h("div", { class: "chat-composer-wrap" }, [
    h("form", {
      class: "chat-composer",
      onsubmit: (event) => {
        event.preventDefault();
        submitChat(textarea.value);
      },
    }, [
      textarea,
      h("button", { type: "submit", disabled: state.chatBusy }, t("send")),
    ]),
    h("div", { class: "composer-foot" }, [
      h("span", {}, t("chatInputHint")),
      visibleMessages.length
        ? h("button", { type: "button", class: "text-btn", onclick: clearChat }, t("clear"))
        : null,
    ]),
  ]);

  mount(main, [
    h("div", { class: "chat-page" }, [stream, composer]),
  ]);

  requestAnimationFrame(() => {
    if (visibleMessages.length > 0 || state.chatBusy) {
      window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "auto" });
    }
  });
}

function chipsFor(criteria, opts) {
  const chips = [];
  if (criteria.areas && criteria.areas.length) chips.push(h("span", { class: "chip" }, criteria.areas.join(", ")));
  if (criteria.excluded_areas && criteria.excluded_areas.length) {
    chips.push(h("span", { class: "chip" }, `Exclude: ${criteria.excluded_areas.join(", ")}`));
  }
  if (criteria.budget_max_weekly) chips.push(h("span", { class: "chip" }, `≤ ${money(criteria.budget_max_weekly)}${t("week")}`));
  if (criteria.bedrooms_min != null) chips.push(h("span", { class: "chip" }, `${criteria.bedrooms_min}+ ${t("beds")}`));
  if (criteria.bathrooms_min != null) chips.push(h("span", { class: "chip" }, `${criteria.bathrooms_min}+ ${t("baths")}`));
  if (criteria.parking_min != null) chips.push(h("span", { class: "chip" }, `${criteria.parking_min}+ ${t("parks")}`));
  (criteria.property_types || []).forEach((item) => chips.push(h("span", { class: "chip" }, item)));
  if (criteria.flood_risk_preference && criteria.flood_risk_preference !== "any") {
    chips.push(h("span", { class: "chip" }, criteria.flood_risk_preference));
  }
  if (criteria.safety_min_score != null) {
    chips.push(h("span", { class: "chip" }, `🛡️ ${t("safetyScore")} ≥ ${criteria.safety_min_score}/5`));
  }
  if (criteria.commute_destination && criteria.commute_max_minutes) {
    const icon = criteria.commute_mode === "drive" ? "🚗" : criteria.commute_mode === "walk" ? "🚶" : "🚌";
    chips.push(h("span", { class: "chip" }, `${icon} ≤ ${criteria.commute_max_minutes} ${t("commuteMin")} → ${criteria.commute_destination}`));
  }
  if (!(opts && opts.excludeNotes) && criteria.subjective_notes) chips.push(h("span", { class: "chip" }, criteria.subjective_notes));
  return chips;
}

function runLine(summary) {
  if (!summary) return "";
  if (summary.mode === "refilter") {
    const count = summary.matches_found != null ? summary.matches_found : 0;
    return state.lang === "zh-Hant"
      ? `本機重篩完成 · ${count} 筆符合`
      : `Re-filtered saved listings · ${count} matches`;
  }
  const bits = ["trademe", "realestate"].map((key) => {
    const note = summary[key];
    if (!note) return "";
    const label = key === "trademe" ? "Trade Me" : "realestate.co.nz";
    const how = note.transport === "fixture" ? t("fixture") : note.transport;
    return `${label}: ${t("fetched")} ${note.count} (${how})`;
  });
  return bits.filter(Boolean).join(" · ");
}

function paginationBar(totalItems) {
  const totalPages = Math.max(1, Math.ceil(totalItems / state.pageSize));
  if (totalItems === 0) return null;
  const start = (state.page - 1) * state.pageSize + 1;
  const end = Math.min(totalItems, state.page * state.pageSize);
  const go = (p) => {
    state.page = Math.min(Math.max(1, p), totalPages);
    renderResults();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };
  const pageBtns = [];
  if (totalPages > 1) {
    pageBtns.push(h("button", { type: "button", class: "ghost sm", disabled: state.page <= 1, onclick: () => go(state.page - 1) }, "← Prev"));
    for (let p = 1; p <= totalPages; p++) {
      pageBtns.push(
        h(
          "button",
          {
            type: "button",
            class: p === state.page ? "sm" : "ghost sm",
            onclick: () => go(p),
          },
          String(p)
        )
      );
    }
    pageBtns.push(h("button", { type: "button", class: "ghost sm", disabled: state.page >= totalPages, onclick: () => go(state.page + 1) }, "Next →"));
  }
  return h("div", { class: "pagination", id: "results-pagination" }, [
    h("span", { class: "meta" }, `Showing ${start}–${end} of ${totalItems}`),
    pageBtns.length ? h("div", { class: "row" }, pageBtns) : null,
  ]);
}

function renderResults() {
  const search = activeSearch();
  if (!search) {
    mount(main, [
      h("h1", {}, t("navResults")),
      h("div", { class: "panel empty" }, [
        h("h2", {}, t("noSearchYetTitle")),
        h("p", { class: "muted" }, t("noSearchYet")),
        h("div", { class: "row", style: "margin-top:16px" }, [
          h("a", { class: "button", href: "#/chat" }, t("goToChat")),
          h("button", { type: "button", class: "ghost", onclick: () => openSearchDialog(null) }, t("setManually")),
        ]),
      ]),
    ]);
    return;
  }
  const summary = search.last_run && search.last_run.summary;
  const fixture = summary && ["trademe", "realestate"].some((key) => summary[key] && summary[key].transport === "fixture");
  const banner = fixture
    ? h("div", { class: "banner" }, [summary.trademe && summary.trademe.detail, summary.realestate && summary.realestate.detail].filter(Boolean).join(" "))
    : null;
  const commuteSummary = summary && summary.commute;
  const commuteBanner = commuteSummary && commuteSummary.status && commuteSummary.status !== "ok"
    ? h("div", { class: "banner spread" }, [
        h("span", {}, commuteSummary.detail || "Commute filter could not run."),
        h("a", { class: "button sm", href: "#/settings" }, t("openSettings")),
      ])
    : null;
  const filters = h("div", { class: "toolbar" }, [
    h("label", { class: "field" }, [t("sort"), h("select", { onchange: (event) => setFilter("sort", event.target.value) }, [
      option("fetched", t("sortFetched"), state.filters.sort),
      option("listed", t("sortListed"), state.filters.sort),
      option("rent_asc", t("sortRentAsc"), state.filters.sort),
      option("rent_desc", t("sortRentDesc"), state.filters.sort),
      option("beds", t("sortBeds"), state.filters.sort),
      option("suburb", t("sortSuburb"), state.filters.sort),
      option("safety", t("sortSafety"), state.filters.sort),
      option("commute", t("sortCommute"), state.filters.sort),
    ])]),
    h("label", { class: "field" }, [t("sort2"), h("select", { onchange: (event) => setFilter("sort2", event.target.value) }, [
      option("", t("sortNone"), state.filters.sort2),
      option("commute", t("sortCommute"), state.filters.sort2),
      option("safety", t("sortSafety"), state.filters.sort2),
      option("rent_asc", t("sortRentAsc"), state.filters.sort2),
      option("rent_desc", t("sortRentDesc"), state.filters.sort2),
      option("listed", t("sortListed"), state.filters.sort2),
      option("beds", t("sortBeds"), state.filters.sort2),
      option("suburb", t("sortSuburb"), state.filters.sort2),
      option("fetched", t("sortFetched"), state.filters.sort2),
    ])]),
    h("label", { class: "field" }, [t("filterText"), h("input", { value: state.filters.q, onchange: (event) => setFilter("q", event.target.value) })]),
    h("label", { class: "field" }, [h("span", {}, t("onlyNew")), h("input", { type: "checkbox", checked: state.filters.onlyNew ? "checked" : null, onchange: (event) => setFilter("onlyNew", event.target.checked) })]),
    h("label", { class: "field" }, [h("span", {}, t("includeRejected")), h("input", { type: "checkbox", checked: state.filters.includeRejected ? "checked" : null, onchange: (event) => setFilter("includeRejected", event.target.checked) })]),
  ]);
  const totalPages = Math.max(1, Math.ceil(state.results.length / state.pageSize));
  if (state.page > totalPages) state.page = totalPages;
  if (state.page < 1) state.page = 1;
  const startIdx = (state.page - 1) * state.pageSize;
  const pageRows = state.results.slice(startIdx, startIdx + state.pageSize);
  const body = pageRows.length
    ? h("div", { class: "list", id: "results-list" }, pageRows.map(resultCard))
    : h("div", { class: "empty", id: "results-empty" }, [h("h2", {}, t("emptyResultsTitle")), h("p", { class: "muted" }, t("emptyResults"))]);
  const pager = paginationBar(state.results.length);
  mount(main, [
    h("p", { style: "margin:0 0 8px" }, [h("a", { href: "#/chat" }, `← ${t("backToChat")}`)]),
    h("div", { class: "spread" }, [
      h("div", {}, [
        h("h1", {}, search.name || t("navResults")),
        h("div", { class: "chips" }, chipsFor(search.criteria || {})),
        search.last_run ? h("p", { class: "meta" }, `${t("last")}: ${when(search.last_run_at)} · ${runLine(search.last_run.summary)}`) : null,
      ]),
      h("div", { class: "row" }, [
        h("button", { onclick: () => runSearch(search.id, "run"), disabled: state.busy }, runButtonContent(search.id, t("runNow"))),
        h("button", { class: "ghost", title: t("refilterTip"), onclick: () => runSearch(search.id, "refilter"), disabled: state.busy }, refilterButtonContent(search.id)),
        stopButton(search.id),
        h("button", { class: "ghost", onclick: () => openSearchDialog(search) }, t("edit")),
        h("a", { class: "button ghost", href: exportHref(search.id) }, t("export")),
      ]),
    ]),
    progressBox(search.id),
    banner,
    commuteBanner,
    crimeFootnote(),
    filters,
    body,
    pager,
  ]);
}

function option(value, label, current) {
  return h("option", { value, selected: value === current ? "selected" : null }, label);
}

function exportHref(searchId) {
  const params = new URLSearchParams({
    sort: state.filters.sort,
    sort2: state.filters.sort2 || "",
    only_new: String(state.filters.onlyNew),
    include_rejected: String(state.filters.includeRejected),
    q: state.filters.q || "",
  });
  return `/api/searches/${searchId}/export.xlsx?${params}`;
}

function floodBadge(row) {
  const risk = row.flood_risk;
  if (!risk || risk === "unknown" || risk === "not_applicable") return null;
  const cls = risk === "high" ? "pill score-low" : risk === "medium" ? "pill score-mid" : "pill score-high";
  return h("span", { class: cls, title: row.flood_detail || "" }, `🌊 ${t("flood")}: ${t(risk) || risk}`);
}

function safetyBadge(row) {
  if (row.crime_score == null) return null;
  const s = Number(row.crime_score);
  const cls = s >= 4 ? "pill score-high" : s === 3 ? "pill score-mid" : "pill score-low";
  const scopeBit = row.crime_scope
    ? (state.lang === "zh-Hant" ? `（${row.crime_scope} ${t("withinScope")}）` : ` (${t("withinScope")} ${row.crime_scope})`)
    : "";
  const areaText = row.crime_area ? `${row.crime_area} · ` : "";
  const tip = row.crime_count != null
    ? `${areaText}${row.crime_count} victimisations · 5 = safest in ${row.crime_scope || "region"}, 1 = highest crime`
    : "";
  return h("span", { class: cls, title: tip }, `🛡️ ${t("safetyScore")} ${s}/5${scopeBit}`);
}

function starButton(isStarred, onClick) {
  const btn = h("button", {
    type: "button",
    class: isStarred ? "star on" : "star",
    title: isStarred ? t("unstar") : t("star"),
    "aria-label": isStarred ? t("unstar") : t("star"),
    onclick: onClick,
  });
  btn.innerHTML = isStarred
    ? '<svg viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>'
    : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>';
  return btn;
}

function dismissButton(isDismissed, onClick) {
  const label = isDismissed ? "Restore" : "Dismiss";
  const btn = h("button", {
    type: "button",
    class: isDismissed ? "dismiss-btn on" : "dismiss-btn",
    title: label,
    "aria-label": label,
    onclick: onClick,
  });
  btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6L6 18M6 6l12 12"/></svg>';
  return btn;
}

function toggleDismiss(id) {
  if (state.dismissed.has(id)) state.dismissed.delete(id);
  else state.dismissed.add(id);
  localStorage.setItem("kete-dismissed", JSON.stringify([...state.dismissed]));
  render();
}

function primaryPhotoUrl(row) {
  const photos = (row.photos && row.photos.length ? row.photos : null)
    || ((row.listings || []).find((l) => l.photos && l.photos.length)?.photos)
    || [];
  const raw = photos[0] || "";
  if (!raw) return "";
  return raw.replace("trademe.tmcdn.co.nz/photoserver/thumb/", "trademe.tmcdn.co.nz/photoserver/tq/");
}

function markOneSeen(row, badgeEl) {
  if (!row || !row.is_new) return;
  row.is_new = false;
  if (badgeEl && badgeEl.parentNode) badgeEl.remove();
  const current = activeSearch();
  if (!current) return;
  if (current.new_count > 0) {
    current.new_count -= 1;
    renderSidebarThreads();
  }
  api(`/api/searches/${current.id}/seen`, {
    method: "POST",
    body: JSON.stringify({ property_id: row.id }),
  }).catch(() => {});
}

function resultThumb(row, primaryUrl, titleText, onOpenListing) {
  const src = primaryPhotoUrl(row);
  if (!src) return null;
  const img = h("img", {
    src,
    alt: titleText || "",
    loading: "lazy",
    referrerpolicy: "no-referrer",
  });
  img.addEventListener("error", () => {
    const wrap = img.closest(".result-thumb");
    if (wrap) wrap.style.display = "none";
  });
  if (primaryUrl) {
    return h("a", { class: "result-thumb", href: primaryUrl, target: "_blank", rel: "noreferrer", onclick: onOpenListing }, [img]);
  }
  return h("div", { class: "result-thumb" }, [img]);
}

function shortDate(iso) {
  if (!iso) return "";
  try {
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return "";
    return dt.toLocaleDateString("en-NZ", { day: "numeric", month: "short", year: "numeric" });
  } catch {
    return "";
  }
}

function setActiveCard(id, cardEl) {
  state.activeCardId = id;
  document.querySelectorAll(".result.active-card").forEach((el) => {
    if (el !== cardEl) el.classList.remove("active-card");
  });
  if (cardEl) cardEl.classList.add("active-card");
}

function resultCard(row) {
  const open = state.openId === row.id;
  const dismissed = state.dismissed.has(row.id);
  const isActive = state.activeCardId === row.id;
  const listings = row.listings || [];
  const primaryUrl = listings.find((item) => item.url)?.url;
  const titleText = row.address || row.title;
  const listedLabel = shortDate(row.listed_at);
  const newBadge = row.is_new ? h("span", { class: "pill clay", style: "margin-right:8px" }, t("unseen")) : null;
  const onOpenListing = () => markOneSeen(row, newBadge);
  const sources = listings.map((item) => {
    const label = item.acquisition === "api" ? `${item.source_label} · ${t("api")}` : item.source_label;
    return item.url
      ? h("a", { class: "pill ink source-link", href: item.url, target: "_blank", rel: "noreferrer", onclick: onOpenListing }, `${label} ↗`)
      : h("span", { class: "pill ink" }, label);
  });
  const cardClasses = ["result", dismissed ? "dismissed" : "", isActive ? "active-card" : ""].filter(Boolean).join(" ");
  const card = h("article", { class: cardClasses, onclick: () => setActiveCard(row.id, card) }, [
    h("div", { class: "result-main" }, [
      h("div", { class: "result-info" }, [
        h("h2", { class: "result-title" }, [
          newBadge,
          primaryUrl
            ? h("a", { href: primaryUrl, target: "_blank", rel: "noreferrer", class: "title-link", onclick: onOpenListing }, titleText)
            : titleText,
          listedLabel ? h("span", { class: "listed-date" }, `Listed ${listedLabel}`) : null,
        ]),
        h("p", { class: "meta result-meta-row" }, [
          money(row.rent_weekly), t("week"), " · ",
          row.bedrooms ?? "?", " ", t("beds"), " · ",
          row.bathrooms ?? "?", " ", t("baths"), " · ",
          row.parking ?? "?", " ", t("parks"),
          row.property_type ? ` · ${row.property_type}` : "",
          row.suburb ? ` · ${row.suburb}` : "",
        ]),
        (safetyBadge(row) || floodBadge(row))
          ? h("div", { class: "row result-badges-row" }, [
              safetyBadge(row),
              floodBadge(row),
            ])
          : null,
        h("div", { class: "row", style: "margin-top:8px" }, [
          row.commute_maps_url
            ? h(
                "a",
                {
                  class: "chip source-link",
                  href: row.commute_maps_url,
                  target: "_blank",
                  rel: "noreferrer",
                  title: row.commute_detail || "",
                },
                row.commute_minutes != null
                  ? `${row.commute_mode === "drive" ? "🚗" : row.commute_mode === "walk" ? "🚶" : "🚌"} ${row.commute_minutes} ${t("commuteMin")} → ${row.commute_destination || ""} ↗`
                  : `🗺️ ${t("commuteLink")} → ${row.commute_destination || ""} ↗`
              )
            : null,
          ...sources,
          h("button", { class: "ghost sm", onclick: () => { state.openId = open ? null : row.id; render(); } }, open ? "–" : "+"),
        ]),
        (row.discrepancies || []).length ? h("p", { class: "pill warn", style: "margin-top:8px;display:inline-block" }, t("discrepancy") + ": " + discrepancyText(row.discrepancies)) : null,
      ]),
      h("div", { class: "result-aside" }, [
        resultThumb(row, primaryUrl, titleText, onOpenListing),
        h("div", { class: "result-aside-btns" }, [
          starButton(Boolean(row.favorite_id), () => toggleStar(row)),
          dismissButton(dismissed, () => toggleDismiss(row.id)),
        ]),
      ]),
    ]),
    open ? detailBlock(row) : null,
  ]);
  return card;
}

function discrepancyText(items) {
  const fields = { rent_weekly: t("rent"), bathrooms: t("baths"), parking: t("parks"), property_type: t("propertyType") };
  return items.map((item) => {
    const values = (item.values || []).map((entry) => `${sourceName(entry.source)} ${entry.value}`).join(" / ");
    return `${fields[item.field] || item.field}: ${values}`;
  }).join("; ");
}

function crimePeriod(status) {
  if (!status || !status.period_start) return t("crimePeriodUnknown");
  if (state.lang === "zh-Hant") {
    const [ys, ms] = status.period_start.split("-");
    const [ye, me] = status.period_end.split("-");
    return `${ys}年${Number(ms)}月–${ye}年${Number(me)}月`;
  }
  return status.period_label || `${status.period_start} – ${status.period_end}`;
}

function crimeFootnote() {
  const status = state.crimeStatus;
  if (!status || !status.loaded) return null;
  return h(
    "p",
    { class: "meta" },
    `${status.attribution || "Source: New Zealand Police, CC BY 4.0"}. ${t("crime")}: ${crimePeriod(status)}. ${t("crimeCaveat")}`
  );
}

function crimeLine(row) {
  const detail = row.crime_detail || "";
  const known = row.crime_level && row.crime_level !== "unknown";
  if (!known && !detail.includes("New Zealand Police")) return null;
  const band = known ? t(row.crime_level) : t("unknown");
  return h("p", { class: "meta" }, `${t("crime")}: ${band}. ${detail}`);
}

function detailBlock(row) {
  const links = (row.listings || []).map((item) =>
    h("p", {}, [h("a", { href: item.url, target: "_blank", rel: "noreferrer" }, `${t("openListing")} · ${item.source_label}`)])
  );
  return h("div", {}, [
    h("p", {}, row.description || ""),
    row.flood_risk && row.flood_risk !== "unknown" ? h("p", { class: "meta" }, `${t("flood")}: ${row.flood_risk}. ${row.flood_detail || ""}`) : null,
    crimeLine(row),
    h("p", { class: "meta" }, `${t("subjective")}: ${stageLabel(row.stage2_status)}${row.stage2_reason ? " — " + row.stage2_reason : ""}`),
    ...links,
  ]);
}

function renderFavorites() {
  const cards = state.favorites.map((fav) => {
    const listings = fav.listings || [];
    const primaryUrl = listings.find((item) => item.url)?.url;
    const sources = listings.map((item) => {
      const label = item.source_label || sourceName(item.source);
      return item.url
        ? h("a", { class: "pill ink source-link", href: item.url, target: "_blank", rel: "noreferrer" }, `${label} ↗`)
        : h("span", { class: "pill ink" }, label);
    });
    const floodKnown = fav.flood_risk && !["unknown", "not_applicable"].includes(fav.flood_risk);
    const floodPill = floodKnown
      ? h("span", { class: fav.flood_risk === "high" ? "pill score-low" : fav.flood_risk === "medium" ? "pill score-mid" : "pill score-high", title: fav.flood_detail || "" }, `🌊 ${t("flood")}: ${t(fav.flood_risk) || fav.flood_risk}`)
      : null;
    const commutePill = fav.commute_maps_url
      ? h(
          "a",
          { class: "chip source-link", href: fav.commute_maps_url, target: "_blank", rel: "noreferrer", title: fav.commute_detail || "" },
          fav.commute_minutes != null
            ? `${fav.commute_mode === "drive" ? "🚗" : fav.commute_mode === "walk" ? "🚶" : "🚌"} ${fav.commute_minutes} ${t("commuteMin")} → ${fav.commute_destination || ""} ↗`
            : `🗺️ ${t("commuteLink")} → ${fav.commute_destination || ""} ↗`
        )
      : null;
    return h("article", { class: "fav card" }, [
      h("div", { class: "spread" }, [
        h("div", {}, [
          h("label", { class: "row" }, [
            h("input", {
              type: "checkbox",
              checked: state.compare.has(fav.id) ? "checked" : null,
              onchange: (event) => toggleCompare(fav.id, event.target.checked),
            }),
            h("h2", { style: "margin:0" }, [
              primaryUrl
                ? h("a", { href: primaryUrl, target: "_blank", rel: "noreferrer", class: "title-link" }, fav.address || "—")
                : (fav.address || "—"),
              fav.delisted ? h("span", { class: "pill warn", style: "margin-left:8px" }, "Possibly delisted") : null,
            ]),
          ]),
          h("p", { class: "meta result-meta-row" }, [
            money(fav.rent_weekly), t("week"), " · ",
            fav.bedrooms ?? "?", " ", t("beds"), " · ",
            fav.bathrooms ?? "?", " ", t("baths"), " · ",
            fav.parking ?? "?", " ", t("parks"),
            fav.property_type ? ` · ${fav.property_type}` : "",
            fav.suburb ? ` · ${fav.suburb}` : "",
            safetyBadge(fav) ? " " : null,
            safetyBadge(fav),
          ]),
        ]),
        starButton(true, () => unstar(fav.id)),
      ]),
      h("div", { class: "row", style: "margin:8px 0 12px" }, [
        commutePill,
        floodPill,
        ...sources,
      ]),
      h("div", { class: "grid" }, [
        h("label", { class: "field" }, [
          t("status"),
          h("select", { onchange: (event) => saveFavorite(fav.id, { status: event.target.value }) }, ["want_to_view", "viewed", "applied", "dropped"].map((status) =>
            h("option", { value: status, selected: fav.status === status ? "selected" : null }, t(status))
          )),
        ]),
        h("label", { class: "field" }, [
          t("notes"),
          h("textarea", { rows: "2", onchange: (event) => saveFavorite(fav.id, { notes: event.target.value }) }, fav.notes || ""),
        ]),
      ]),
    ]);
  });
  mount(main, [
    h("div", { class: "spread" }, [
      h("h1", {}, t("favoritesTitle")),
      h("div", { class: "row" }, [
        h("a", { class: "button", href: "#/compare" }, t("compare")),
        h("a", { class: "button ghost", href: "/api/favorites/export.xlsx" }, t("export")),
      ]),
    ]),
    crimeFootnote(),
    state.favorites.length
      ? h("div", { class: "list" }, cards)
      : h("div", { class: "empty" }, [h("h2", {}, t("emptyFavoritesTitle")), h("p", { class: "muted" }, t("emptyFavorites"))]),
  ]);
}

function renderCompare() {
  const chosen = state.favorites.filter((fav) => state.compare.has(fav.id));
  if (chosen.length < 2) {
    main.replaceChildren(h("div", { class: "panel" }, [h("h1", {}, t("compare")), h("p", {}, t("compareNeed")), h("a", { href: "#/favorites" }, t("navFavorites"))]));
    return;
  }
  const fields = [
    ["rent_weekly", t("rent")],
    ["bedrooms", t("beds")],
    ["bathrooms", t("baths")],
    ["parking", t("parks")],
    ["property_type", t("propertyType")],
    ["suburb", t("suburb")],
    ["status", t("status")],
    ["notes", t("notes")],
    ["flood_risk", t("flood")],
    ["crime_level", t("crime")],
  ];
  const head = h("tr", {}, [h("th", {}, ""), ...chosen.map((fav) => h("th", {}, fav.address))]);
  const body = fields.map(([field, label]) =>
    h("tr", {}, [
      h("th", {}, label),
      ...chosen.map((fav) => h("td", {}, compareCell(field, fav[field]))),
    ])
  );
  mount(main, [
    h("p", {}, [h("a", { href: "#/favorites" }, "← " + t("navFavorites"))]),
    h("h1", {}, t("compare")),
    crimeFootnote(),
    h("div", { class: "card compare-table" }, [h("table", {}, [h("thead", {}, [head]), h("tbody", {}, body)])]),
  ]);
}

function compareCell(field, value) {
  if (value == null || value === "") return "—";
  if (field === "rent_weekly") return money(value);
  if (field === "status" || field === "flood_risk" || field === "crime_level") return t(value) === value ? String(value) : t(value);
  return String(value);
}

const MODEL_PRESETS = {
  gemini: [
    ["gemini/gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite (Recommended)"],
    ["gemini/gemini-3.5-flash", "Gemini 3.5 Flash"],
    ["gemini/gemini-3.5-pro", "Gemini 3.5 Pro"],
    ["gemini/gemini-2.5-flash", "Gemini 2.5 Flash (Legacy)"],
    ["gemini/gemini-2.0-flash", "Gemini 2.0 Flash (Legacy)"],
  ],
  openrouter: [
    ["openrouter/openrouter/free", "OpenRouter Auto Free (Recommended)"],
    ["openrouter/google/gemma-3-27b-it:free", "Gemma 3 27B (Free)"],
    ["openrouter/meta-llama/llama-3.3-70b-instruct:free", "Llama 3.3 70B (Free)"],
    ["openrouter/deepseek/deepseek-r1:free", "DeepSeek R1 (Free)"],
  ],
  groq: [
    ["groq/llama-3.3-70b-versatile", "Llama 3.3 70B Versatile"],
    ["groq/llama-3.1-8b-instant", "Llama 3.1 8B Instant"],
    ["groq/qwen/qwen3-32b", "Qwen 3 32B"],
  ],
  paid: [
    ["gpt-4o-mini", "OpenAI GPT-4o mini"],
    ["gpt-4o", "OpenAI GPT-4o"],
    ["anthropic/claude-sonnet-4-20250514", "Anthropic Claude Sonnet"],
    ["anthropic/claude-3-5-haiku-latest", "Anthropic Claude 3.5 Haiku"],
    ["gemini/gemini-2.5-pro", "Google Gemini 2.5 Pro"],
    ["xai/grok-3-mini", "xAI Grok 3 mini"],
  ],
  ollama: [
    ["ollama/llama3.2", "Llama 3.2"],
    ["ollama/qwen2.5", "Qwen 2.5"],
    ["ollama/gemma3", "Gemma 3"],
    ["ollama/mistral", "Mistral"],
  ],
};

function modelSelector(item, index) {
  const presets = MODEL_PRESETS[item.id] || MODEL_PRESETS[item.provider] || [];
  const current = item.model || "";
  const isPreset = presets.some(([value]) => value === current);
  const customInput = h("input", {
    name: `model-custom-${index}`,
    value: isPreset ? "" : current,
    placeholder: t("modelCustomPlaceholder"),
    style: isPreset ? "display:none;margin-top:6px" : "margin-top:6px",
  });
  const select = h(
    "select",
    {
      name: `model-${index}`,
      onchange: (event) => {
        const custom = event.target.value === "__custom__";
        customInput.style.display = custom ? "" : "none";
        if (custom) customInput.focus();
      },
    },
    [
      ...presets.map(([value, label]) => option(value, `${label} — ${value}`, isPreset ? current : "__custom__")),
      option("__custom__", t("modelCustom"), isPreset ? current : "__custom__"),
    ]
  );
  return h("label", { class: "field" }, [t("model"), select, customInput]);
}

function markSettingsDirty() {
  if (state.settingsDirty) return;
  state.settingsDirty = true;
  const btn = $("#settings-save-btn");
  if (btn) {
    btn.disabled = false;
    btn.classList.remove("save-clean");
    btn.textContent = t("save");
  }
}

function renderSettings() {
  const settings = state.settings;
  if (!settings) return;
  const chain = (settings.llm_chain || []).map((item, index) =>
    h("div", { class: "chain" }, [
      h("div", { class: "spread" }, [
        h("strong", {}, item.label || item.id),
        h("div", { class: "row" }, [
          h("button", { type: "button", class: "ghost", onclick: () => moveChain(index, -1) }, t("up")),
          h("button", { type: "button", class: "ghost", onclick: () => moveChain(index, 1) }, t("down")),
        ]),
      ]),
      h("label", { class: "row" }, [h("input", { type: "checkbox", name: `enabled-${index}`, checked: item.enabled ? "checked" : null }), t("enabled")]),
      modelSelector(item, index),
      h("label", { class: "field" }, [
        h("span", { class: "field-head" }, [
          h("span", {}, t("apiKey")),
          item.api_key_set ? h("span", { class: "chip" }, `${t("keySetBadge")} ${item.api_key || ""}`.trim()) : null,
        ]),
        h("input", { name: `key-${index}`, type: "password", placeholder: item.api_key_set ? t("keySet") : "", autocomplete: "off" }),
      ]),
      (item.id === "ollama" || item.provider === "ollama")
        ? h("label", { class: "field" }, [t("apiBase"), h("input", { name: `base-${index}`, value: item.api_base || "" })])
        : null,
    ])
  );
  const form = h("form", { class: "settings-form", onsubmit: saveSettings, oninput: markSettingsDirty, onchange: markSettingsDirty }, [
    h("h1", {}, t("navSettings")),
    h("p", { class: "muted" }, t("settingsLead")),
    h("h2", {}, t("googleMaps")),
    h("p", { class: "muted" }, t("googleMapsHint")),
    h("div", { id: "transit-status" }, transitStatusNodes()),
    h("div", { class: "row" }, [
      h("button", { type: "button", onclick: beginTransitUpdate, disabled: state.transitStatus && state.transitStatus.state === "running" }, state.transitStatus && state.transitStatus.state === "running" ? t("transitRunning") : t("updateTransit")),
    ]),
    secretField(t("googleMapsApiKey"), "google_maps_api_key", settings.google_maps_api_key_set, settings.google_maps_api_key),
    h("p", { class: "muted" }, t("googleMapsKeyHint")),
    h("h2", {}, t("trademe")),
    h("p", { class: "muted" }, t("trademeHint")),
    field(t("consumerKey"), "trademe_consumer_key", settings.trademe_consumer_key || ""),
    secretField(t("consumerSecret"), "trademe_consumer_secret", settings.trademe_consumer_secret_set, settings.trademe_consumer_secret),
    h("h2", {}, t("scrape")),
    field(t("delay"), "scrape_delay_seconds", settings.scrape_delay_seconds, "number"),
    field(t("pages"), "scrape_max_pages", settings.scrape_max_pages, "number"),
    h("label", { class: "row" }, [h("input", { type: "checkbox", name: "enrich_on_run", checked: settings.enrich_on_run ? "checked" : null }), t("enrich")]),
    h("h2", {}, t("models")),
    h("p", { class: "muted" }, t("modelsHint")),
    ...chain,
    field(t("cooldown"), "llm_cooldown_seconds", settings.llm_cooldown_seconds, "number"),
    h("h2", {}, t("crime")),
    h("div", { id: "crime-status" }, crimeStatusNodes()),
    h("div", { class: "row" }, [
      h("button", { type: "button", onclick: beginCrimeUpdate, disabled: state.crimeStatus && state.crimeStatus.state === "running" }, state.crimeStatus && state.crimeStatus.state === "running" ? t("crimeRunning") : t("updateCrime")),
      h("label", { class: "button ghost" }, [t("uploadCrime"), h("input", { type: "file", accept: ".csv,text/csv", style: "display:none", onchange: uploadCrimeCsv })]),
    ]),
    field(t("crimeCsv"), "crime_csv_path", settings.crime_csv_path || ""),
    h("p", { class: "muted" }, t("crimeHint")),
    h(
      "button",
      {
        type: "submit",
        id: "settings-save-btn",
        class: state.settingsDirty ? "" : "save-clean",
        disabled: !state.settingsDirty,
      },
      state.settingsDirty ? t("save") : t("saved")
    ),
  ]);
  main.replaceChildren(form);
}

function transitStatusNodes() {
  const status = state.transitStatus || {};
  const lines = [];
  if (status.loaded) {
    lines.push(`${status.source || "Auckland Transport (AT GTFS)"} · ${status.stops || 0} stops · ${status.routes || 0} routes`);
    if (status.updated_at) lines.push(status.updated_at);
  } else {
    lines.push(t("transitNotLoaded"));
  }
  if (status.progress) lines.push(status.progress);
  if (status.error) lines.push(status.error);
  return lines.filter(Boolean).map((line) => h("p", { class: status.error ? "pill warn" : "meta" }, line));
}

async function refreshTransitStatus() {
  state.transitStatus = await api("/api/transit/status");
  const node = document.getElementById("transit-status");
  if (node) node.replaceChildren(...transitStatusNodes());
}

async function beginTransitUpdate() {
  try {
    await api("/api/transit/update", { method: "POST" });
  } catch (err) {
    toast(err.message);
    return;
  }
  if (state.transitTimer) clearInterval(state.transitTimer);
  state.transitTimer = setInterval(async () => {
    try {
      await refreshTransitStatus();
    } catch (err) {
      toast(err.message);
      clearInterval(state.transitTimer);
      return;
    }
    if (state.transitStatus.state !== "running") {
      clearInterval(state.transitTimer);
      toast(state.transitStatus.error || state.transitStatus.progress || t("saved"));
      if (document.getElementById("transit-status")) render();
    }
  }, 1500);
}

function crimeStatusNodes() {
  const status = state.crimeStatus || {};
  const nodes = [];
  if (status.state === "running") {
    const pct = Math.max(5, Math.min(100, Number(status.percent || 5)));
    nodes.push(
      h("div", { class: "progress-box" }, [
        h("div", { class: "progress-head" }, [
          h("span", { class: "progress-label" }, status.progress || t("crimeRunning")),
          h("span", { class: "progress-pct" }, `${pct}%`),
        ]),
        h("div", { class: "progress-track" }, [
          h("div", { class: "progress-fill", style: `width:${pct}%` }),
        ]),
      ])
    );
    return nodes;
  }
  const source = status.attribution || "Source: New Zealand Police, CC BY 4.0";
  const line = status.updated_at ? `${source} · Last updated: ${when(status.updated_at)}` : source;
  nodes.push(h("p", { class: "meta" }, line));
  if (status.error) {
    nodes.push(h("p", { class: "pill warn" }, status.error));
  }
  return nodes;
}

async function refreshCrimeStatus() {
  state.crimeStatus = await api("/api/crime/status");
  const node = document.getElementById("crime-status");
  if (node) node.replaceChildren(...crimeStatusNodes());
}

async function beginCrimeUpdate() {
  try {
    await api("/api/crime/update", { method: "POST" });
  } catch (err) {
    toast(err.message);
    return;
  }
  await refreshCrimeStatus();
  if (state.crimeTimer) clearInterval(state.crimeTimer);
  state.crimeTimer = setInterval(async () => {
    try {
      await refreshCrimeStatus();
    } catch (err) {
      toast(err.message);
      clearInterval(state.crimeTimer);
      return;
    }
    if (state.crimeStatus.state !== "running") {
      clearInterval(state.crimeTimer);
      toast(state.crimeStatus.error || state.crimeStatus.progress || t("saved"));
      const button = document.querySelector("#crime-status");
      if (button) render();
    }
  }, 1500);
}

async function uploadCrimeCsv(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const body = new FormData();
  body.append("file", file);
  const response = await fetch("/api/crime/upload", { method: "POST", body });
  if (!response.ok) {
    toast(t("loadError"));
    return;
  }
  toast(t("saved"));
  await refresh();
}

function field(label, name, value, type) {
  return h("label", { class: "field" }, [label, h("input", { name, type: type || "text", value: value == null ? "" : String(value) })]);
}

function secretField(label, name, isSet, masked) {
  return h("label", { class: "field" }, [
    h("span", { class: "field-head" }, [
      h("span", {}, label),
      isSet ? h("span", { class: "chip" }, `${t("keySetBadge")} ${masked || ""}`.trim()) : null,
    ]),
    h("input", { name, type: "password", placeholder: isSet ? t("keySet") : "", autocomplete: "new-password" }),
  ]);
}

async function setFilter(key, value) {
  state.filters[key] = value;
  if (key === "sort") localStorage.setItem("kete-sort", value);
  if (key === "sort2") localStorage.setItem("kete-sort2", value);
  state.page = 1;
  if (activeSearch()) {
    await loadResults();
    render();
  }
}

async function syncLiveResults(searchId) {
  if (state.view !== "results" || state.searchId !== searchId) return;
  const params = new URLSearchParams({
    sort: state.filters.sort,
    sort2: state.filters.sort2 || "",
    only_new: String(state.filters.onlyNew),
    include_rejected: String(state.filters.includeRejected),
    q: state.filters.q || "",
  });
  const incoming = await api(`/api/searches/${searchId}/results?${params}`);
  if (!Array.isArray(incoming)) return;

  const incomingIds = new Set(incoming.map((r) => r.id));
  const hadRemoved = state.results.some((r) => !incomingIds.has(r.id));
  if (hadRemoved) {
    state.results = incoming;
    renderResults();
    return;
  }
  if (!incoming.length) return;

  const existingIds = new Set(state.results.map((r) => r.id));
  const brandNew = incoming.filter((r) => !existingIds.has(r.id));
  if (!brandNew.length) return;

  const prevCount = state.results.length;
  state.results = [...state.results, ...brandNew];

  const listEl = document.getElementById("results-list");
  if (!listEl) {
    renderResults();
    return;
  }

  // Append only items that fall on the currently viewed page so existing cards never jump
  const pageStart = (state.page - 1) * state.pageSize;
  const pageEnd = state.page * state.pageSize;
  for (let i = Math.max(prevCount, pageStart); i < Math.min(state.results.length, pageEnd); i++) {
    listEl.append(resultCard(state.results[i]));
  }
  const pagerEl = document.getElementById("results-pagination");
  const nextPager = paginationBar(state.results.length);
  if (pagerEl && nextPager) {
    pagerEl.replaceWith(nextPager);
  } else if (nextPager) {
    listEl.after(nextPager);
  }
}

async function runSearch(id, mode = "run") {
  state.busy = true;
  state.runningSearchId = id;
  state.runningMode = mode;
  state.runProgress = { running: true, percent: 8, stage: "starting", detail: mode === "refilter" ? t("refilter") : t("running"), search_id: id, matches_found: 0 };
  let autoOpened = false;
  let lastLiveFetch = 0;
  render();
  const poll = setInterval(async () => {
    try {
      const status = await api("/api/searches/run-status");
      if (status && status.running) {
        state.runProgress = status;
        if (status.search_id != null) state.runningSearchId = status.search_id;
        syncProgressDom();
        if ((status.matches_found || 0) > 0) {
          if (!autoOpened && state.searchId === id && state.view === "chat") {
            autoOpened = true;
            state.page = 1;
            state.view = "results";
            history.replaceState(null, "", "#/results");
            await loadResults();
            render();
            lastLiveFetch = Date.now();
          } else if (state.searchId === id && state.view === "results" && Date.now() - lastLiveFetch >= 1800) {
            lastLiveFetch = Date.now();
            await syncLiveResults(id);
          }
        }
      }
    } catch (_err) {
      /* ignore transient poll error */
    }
  }, 900);
  try {
    const endpoint = mode === "refilter" ? `/api/searches/${id}/refilter` : `/api/searches/${id}/run`;
    const result = await api(endpoint, { method: "POST" });
    const commuteInfo = result.summary && result.summary.commute;
    if (commuteInfo && commuteInfo.status === "missing_key") {
      toast(commuteInfo.detail || "Please download AT GTFS or add a Google Maps API key in Settings first.");
    } else if (result.summary && result.summary.cancelled) {
      toast("Search stopped.");
    } else {
      toast(runLine(result.summary));
    }
    if (state.searchId === id && state.view === "chat") {
      state.page = 1;
      location.hash = "#/results";
      await refresh();
    } else if (state.searchId === id && state.view === "results") {
      if (mode === "refilter") {
        state.page = 1;
        await refresh();
      } else {
        await syncLiveResults(id);
        const searches = await api("/api/searches");
        state.searches = searches;
        renderSidebarThreads();
      }
    } else {
      await refresh();
    }
  } catch (err) {
    toast(err.message);
  } finally {
    clearInterval(poll);
    state.busy = false;
    state.runningSearchId = null;
    state.runningMode = null;
    state.runProgress = { running: false, percent: 0, stage: "", detail: "", matches_found: 0 };
    if (state.view === "results") {
      const box = document.querySelector(".progress-box");
      if (box) box.remove();
      document.querySelectorAll(".stop-btn").forEach((el) => el.remove());
      document.querySelectorAll("main .spread .row button").forEach((btn) => {
        btn.disabled = false;
      });
      const runBtn = document.querySelector("main .spread .row button");
      if (runBtn) {
        runBtn.textContent = t("runNow");
      }
    } else {
      render();
    }
  }
}

async function postSearch(id, action) {
  await api(`/api/searches/${id}/${action}`, { method: "POST" });
  await refresh();
}

async function toggleStar(row) {
  const prevFavId = row.favorite_id;
  // Optimistic instant UI toggle so clicking star never feels frozen during active searches
  row.favorite_id = prevFavId ? null : -1;
  render();
  try {
    if (prevFavId) {
      await api(`/api/favorites/${prevFavId}`, { method: "DELETE" });
      state.favorites = state.favorites.filter((f) => f.id !== prevFavId);
      toast(t("unstar"));
    } else {
      const created = await api("/api/favorites", { method: "POST", body: JSON.stringify({ property_id: row.id }) });
      row.favorite_id = created && created.id ? created.id : prevFavId;
      if (created && created.id && !state.favorites.some((f) => f.id === created.id)) {
        state.favorites = [created, ...state.favorites];
      }
      toast(t("star"));
    }
    updateBadges();
  } catch (err) {
    row.favorite_id = prevFavId;
    render();
    toast(err.message);
  }
}

async function unstar(id) {
  await api(`/api/favorites/${id}`, { method: "DELETE" });
  state.compare.delete(id);
  localStorage.setItem("kete-compare", JSON.stringify([...state.compare]));
  await refresh();
}

async function saveFavorite(id, patch) {
  await api(`/api/favorites/${id}`, { method: "PUT", body: JSON.stringify(patch) });
  toast(t("saved"));
  await refresh();
}

function toggleCompare(id, on) {
  if (on) state.compare.add(id);
  else state.compare.delete(id);
  localStorage.setItem("kete-compare", JSON.stringify([...state.compare]));
}

async function markAll(id) {
  await api(`/api/searches/${id}/seen`, { method: "POST", body: JSON.stringify({ all: true }) });
  await refresh();
}

function openSearchDialog(search) {
  const criteria = (search && search.criteria) || {};
  const dialog = $("#search-dialog");
  const form = h("form", { onsubmit: (event) => saveSearchForm(event, search && search.id) }, [
    h("h2", {}, search ? t("edit") : t("setManually")),
    h("label", { class: "field" }, [t("areas"), h("input", { name: "areas", value: (criteria.areas || []).join(", ") }), h("span", {}, t("areasHint"))]),
    h("label", { class: "field" }, ["Exclude areas (optional)", h("input", { name: "excluded_areas", placeholder: "e.g. City Centre, Auckland CBD", value: (criteria.excluded_areas || []).join(", ") })]),
    h("div", { class: "grid" }, [
      field(t("budgetMin"), "budget_min_weekly", criteria.budget_min_weekly ?? "", "number"),
      field(t("budgetMax"), "budget_max_weekly", criteria.budget_max_weekly ?? "", "number"),
      field(t("bedroomsMin"), "bedrooms_min", criteria.bedrooms_min ?? "", "number"),
      field(t("bedroomsMax"), "bedrooms_max", criteria.bedrooms_max ?? "", "number"),
      field(t("bathroomsMin"), "bathrooms_min", criteria.bathrooms_min ?? "", "number"),
      field(t("parkingMin"), "parking_min", criteria.parking_min ?? "", "number"),
    ]),
    h("label", { class: "field" }, [t("propertyType"), h("input", { name: "property_types", value: (criteria.property_types || []).join(", ") })]),
    h("div", { class: "grid" }, [
      h("label", { class: "field" }, [t("floodPref"), h("select", { name: "flood_risk_preference" }, [
        option("any", t("floodAny"), criteria.flood_risk_preference || "any"),
        option("avoid_high", t("floodHigh"), criteria.flood_risk_preference || "any"),
        option("avoid_medium_and_high", t("floodMed"), criteria.flood_risk_preference || "any"),
      ])]),
      h("label", { class: "field" }, [t("safetyMinPref"), h("select", { name: "safety_min_score" }, [
        option("", t("safetyAny"), criteria.safety_min_score != null ? String(criteria.safety_min_score) : ""),
        option("2", "≥ 2/5", criteria.safety_min_score != null ? String(criteria.safety_min_score) : ""),
        option("3", "≥ 3/5", criteria.safety_min_score != null ? String(criteria.safety_min_score) : ""),
        option("4", "≥ 4/5", criteria.safety_min_score != null ? String(criteria.safety_min_score) : ""),
        option("5", "5/5", criteria.safety_min_score != null ? String(criteria.safety_min_score) : ""),
      ])]),
    ]),
    h("label", { class: "field" }, [t("commuteDestination"), h("input", { name: "commute_destination", placeholder: t("commuteDestinationHint"), value: criteria.commute_destination || "" })]),
    h("div", { class: "grid" }, [
      h("label", { class: "field" }, [t("commuteMode"), h("select", { name: "commute_mode" }, [
        option("transit", t("commuteTransit"), criteria.commute_mode || "transit"),
        option("drive", t("commuteDrive"), criteria.commute_mode || "transit"),
        option("walk", t("commuteWalk"), criteria.commute_mode || "transit"),
      ])]),
      field(t("commuteMaxMinutes"), "commute_max_minutes", criteria.commute_max_minutes ?? "", "number"),
    ]),
    h("label", { class: "field" }, [t("subjectiveNotes"), h("textarea", { name: "subjective_notes", rows: "2" }, criteria.subjective_notes || ""), h("span", {}, t("subjectiveHint"))]),
    h("div", { class: "row" }, [
      h("button", { type: "submit" }, t("save")),
      h("button", { type: "button", class: "ghost", onclick: () => dialog.close() }, t("cancel")),
    ]),
  ]);
  dialog.replaceChildren(form);
  dialog.showModal();
}

async function saveSearchForm(event, id) {
  event.preventDefault();
  const data = new FormData(event.target);
  const num = (name) => {
    const value = data.get(name);
    return value === "" || value == null ? null : Number(value);
  };
  const split = (name) => String(data.get(name) || "").split(",").map((item) => item.trim()).filter(Boolean);
  const body = {
    interval_minutes: 1440,
    preferred_hour: null,
    email_alerts: false,
    paused: false,
    criteria: {
      areas: split("areas"),
      excluded_areas: split("excluded_areas"),
      budget_min_weekly: num("budget_min_weekly"),
      budget_max_weekly: num("budget_max_weekly"),
      bedrooms_min: num("bedrooms_min"),
      bedrooms_max: num("bedrooms_max"),
      bathrooms_min: num("bathrooms_min"),
      parking_min: num("parking_min"),
      property_types: split("property_types"),
      flood_risk_preference: data.get("flood_risk_preference"),
      safety_min_score: num("safety_min_score"),
      commute_destination: data.get("commute_destination") || "",
      commute_mode: data.get("commute_mode") || "transit",
      commute_max_minutes: num("commute_max_minutes"),
      subjective_notes: data.get("subjective_notes") || "",
    },
  };
  const saved = id
    ? await api(`/api/searches/${id}`, { method: "PUT", body: JSON.stringify(body) })
    : await api("/api/searches", { method: "POST", body: JSON.stringify(body) });
  $("#search-dialog").close();
  state.searchId = saved.id;
  await refresh();
}

function moveChain(index, delta) {
  const chain = state.settings.llm_chain;
  const next = index + delta;
  if (next < 0 || next >= chain.length) return;
  const [item] = chain.splice(index, 1);
  chain.splice(next, 0, item);
  state.settingsDirty = true;
  renderSettings();
}

async function saveSettings(event) {
  event.preventDefault();
  const data = new FormData(event.target);
  const chain = (state.settings.llm_chain || []).map((item, index) => {
    const selectedModel = data.get(`model-${index}`);
    const model = selectedModel === "__custom__" ? (data.get(`model-custom-${index}`) || item.model || "") : selectedModel;
    return {
      ...item,
      enabled: data.get(`enabled-${index}`) === "on",
      treat_as_free: Boolean(item.treat_as_free),
      model: String(model || "").trim(),
      api_base: data.has(`base-${index}`) ? data.get(`base-${index}`) : (item.api_base || ""),
      api_key: data.get(`key-${index}`) || "",
    };
  });
  const values = {
    google_maps_api_key: data.get("google_maps_api_key") || "",
    trademe_consumer_key: data.get("trademe_consumer_key"),
    trademe_consumer_secret: data.get("trademe_consumer_secret") || "",
    fixture_mode: "never",
    scrape_delay_seconds: Number(data.get("scrape_delay_seconds")),
    scrape_max_pages: String(data.get("scrape_max_pages") || "").trim() === "" ? 0 : Number(data.get("scrape_max_pages")),
    enrich_on_run: data.get("enrich_on_run") === "on",
    llm_cooldown_seconds: Number(data.get("llm_cooldown_seconds")),
    crime_csv_path: data.get("crime_csv_path"),
    llm_chain: chain,
  };
  state.settings = await api("/api/settings", { method: "PUT", body: JSON.stringify({ values }) });
  state.settingsDirty = false;
  render();
}

async function sendTestEmail() {
  try {
    await api("/api/settings/test-email", { method: "POST" });
    toast(t("testEmail"));
  } catch (err) {
    toast(err.message);
  }
}

async function submitChat(text) {
  const message = (text || "").trim();
  if (!message || state.chatBusy) return;
  const isNew = state.newThread;
  state.chatDraft = "";
  state.chatBusy = true;
  state.messages.push({ role: "user", content: message });
  render();
  try {
    const current = activeSearch();
    const result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        search_id: isNew ? null : (current ? current.id : null),
        new_thread: isNew,
      }),
    });
    if (result.active_search_id) {
      state.newThread = false;
      state.searchId = result.active_search_id;
      localStorage.setItem("kete-thread-id", String(result.active_search_id));
      state.chatBusy = false;
      await refresh();
    } else {
      state.chatBusy = false;
      if (result.reply) state.messages.push({ role: "assistant", content: result.reply });
      render();
    }
  } catch (err) {
    state.chatBusy = false;
    toast(err.message);
    render();
  }
}

async function clearChat() {
  const current = activeSearch();
  const qs = current ? `?search_id=${current.id}` : "";
  await api(`/api/chat${qs}`, { method: "DELETE" });
  state.messages = [];
  render();
}

$("#new-chat-btn").addEventListener("click", () => {
  startNewThread();
});
window.addEventListener("hashchange", () => {
  const targetHash = location.hash || "#/chat";
  if (state.view === "settings" && state.settingsDirty && targetHash !== "#/settings") {
    history.replaceState(null, "", "#/settings");
    confirmLeaveSettings(() => {
      location.hash = targetHash;
    });
    return;
  }
  parseRoute();
  refresh();
});
window.addEventListener("beforeunload", (event) => {
  if (state.view === "settings" && state.settingsDirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});

async function attachRunningSearch() {
  if (state.busy) return;
  try {
    const status = await api("/api/searches/run-status");
    if (!status || !status.running) return;
    const id = status.search_id;
    state.busy = true;
    state.runningSearchId = id;
    state.runProgress = status;
    let lastLiveFetch = 0;
    render();
    const poll = setInterval(async () => {
      try {
        const cur = await api("/api/searches/run-status");
        if (cur && cur.running) {
          state.runProgress = cur;
          if (cur.search_id != null) state.runningSearchId = cur.search_id;
          syncProgressDom();
          if ((cur.matches_found || 0) > 0 && state.searchId === id && state.view === "results" && Date.now() - lastLiveFetch >= 1800) {
            lastLiveFetch = Date.now();
            await syncLiveResults(id);
          }
        } else {
          clearInterval(poll);
          state.busy = false;
          state.runningSearchId = null;
          state.runProgress = { running: false, percent: 0, stage: "", detail: "", matches_found: 0 };
          if (state.searchId === id && state.view === "results") {
            await syncLiveResults(id);
            const searches = await api("/api/searches");
            state.searches = searches;
            renderSidebarThreads();
            const box = document.querySelector(".progress-box");
            if (box) box.remove();
            document.querySelectorAll(".stop-btn").forEach((el) => el.remove());
            const runBtn = document.querySelector("main .spread button");
            if (runBtn) {
              runBtn.disabled = false;
              runBtn.textContent = t("runNow");
            }
          } else {
            await refresh();
          }
        }
      } catch (_err) {
        /* ignore transient poll error */
      }
    }, 900);
  } catch (_err) {
    /* ignore startup check error */
  }
}

function initSidebarResize() {
  const layout = document.querySelector(".app-layout");
  const handle = document.getElementById("sidebar-resizer");
  if (!layout || !handle) return;
  const MIN_W = 180;
  const MAX_W = 480;
  const DEFAULT_W = 248;
  const applyWidth = (w) => {
    const clamped = Math.max(MIN_W, Math.min(MAX_W, Math.round(w)));
    layout.style.setProperty("--sidebar-w", `${clamped}px`);
    return clamped;
  };
  const saved = Number(localStorage.getItem("kete-sidebar-width"));
  if (saved >= MIN_W && saved <= MAX_W) {
    applyWidth(saved);
  }
  handle.addEventListener("dblclick", () => {
    applyWidth(DEFAULT_W);
    localStorage.removeItem("kete-sidebar-width");
  });
  handle.addEventListener("mousedown", (e) => {
    e.preventDefault();
    handle.classList.add("dragging");
    document.body.classList.add("sidebar-resizing");
    const onMove = (ev) => {
      const w = applyWidth(ev.clientX);
      localStorage.setItem("kete-sidebar-width", String(w));
    };
    const onUp = () => {
      handle.classList.remove("dragging");
      document.body.classList.remove("sidebar-resizing");
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
}

initSidebarResize();
parseRoute();
refresh().then(() => attachRunningSearch());
