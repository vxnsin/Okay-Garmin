const $ = (id) => document.getElementById(id);
const api = () => window.pywebview.api;
const t = (key, vars) => I18n.t(key, vars);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

const SLOT = "{}";
const OPTIONS = {
  media: ["play_pause", "next", "previous", "volume_up", "volume_down", "mute"],
  spotify: ["play", "queue", "current", "pause", "resume", "next", "previous", "shuffle_on", "shuffle_off", "shuffle_toggle",
    "repeat_all", "repeat_track", "repeat_off", "repeat_cycle", "like", "unlike", "like_toggle", "volume_up", "volume_down"],
  system: ["lock", "sleep", "shutdown", "restart", "cancel_shutdown", "logoff", "screenshot", "snip", "show_desktop",
    "task_manager", "switch_window", "minimize", "maximize", "close_window", "snap_left", "snap_right", "volume_set", "empty_recycle_bin"],
  info: ["time", "date"],
  timer: ["start", "cancel"],
};
const TYPES = ["hotkey", "media", "spotify", "app", "url", "text", "system", "timer", "info", "speak", "shell", "file", "folder", "run"];
const URL_PRESETS = {
  google: "https://www.google.com/search?q={}",
  youtube: "https://www.youtube.com/results?search_query={}",
  wikipedia: "https://de.wikipedia.org/w/index.php?search={}",
  maps: "https://www.google.com/maps/search/{}",
  duckduckgo: "https://duckduckgo.com/?q={}",
};
const ACTIVE = new Set(["verifying", "armed", "recording", "transcribing", "executing"]);

let config = null;
let devices = [];
let openIndex = -1;
let wordmark = null;
let meter = null;
let lastLevel = 0;
let updateInfo = null;
let timers = [];
let state = "starting";
const history = [];

function toast(message, kind) {
  const el = document.createElement("div");
  el.className = "toast" + (kind === "error" ? " err" : "");
  el.textContent = message;
  $("toasts").appendChild(el);
  setTimeout(() => el.classList.add("out"), 3600);
  setTimeout(() => el.remove(), 4000);
}

let saveTimer = null;
function save(immediate) {
  clearTimeout(saveTimer);
  const run = async () => {
    try {
      await api().save_config(config);
    } catch (e) {
      toast(String(e), "error");
    }
  };
  if (immediate) run();
  else saveTimer = setTimeout(run, 350);
}

function showPage(name) {
  document.querySelectorAll("#nav .ws").forEach((b) => b.classList.toggle("on", b.dataset.page === name));
  document.querySelectorAll(".pg").forEach((p) => p.classList.toggle("on", p.id === "page-" + name));
  const page = $("page-" + name);
  const h1 = page.querySelector("h1[data-title]");
  if (h1) Mosaic.scramble(h1, t(h1.dataset.title));
  page.querySelectorAll(".box").forEach((b, i) => {
    b.classList.remove("gin");
    void b.offsetWidth;
    b.style.setProperty("--i", i);
    b.classList.add("gin");
  });
  if (name === "overview") buildWordmark();
}

function buildWordmark() {
  if (wordmark) wordmark.stop();
  const width = $("wordmark").parentElement.clientWidth || 600;
  const cell = Math.max(4, Math.min(9, Math.floor(width / 72)));
  wordmark = Mosaic.text($("wordmark"), "OKAY GARMIN", { cell, spread: 1100 });
}

function renderState(next, extra) {
  state = next;
  const text = t("state." + next);
  $("stateText").textContent = text;
  $("barState").textContent = text;
  for (const dot of [$("stateDot"), $("barDot")]) {
    dot.className = "dot" + (next === "listening" ? " on" : ACTIVE.has(next) ? " hot" : next === "error" ? " err" : "");
  }
  const paused = next === "paused";
  $("pauseBtn").innerHTML = `<span class="k">${paused ? "▶" : "⏸"}</span>${esc(t(paused ? "overview.resume" : "overview.pause"))}`;
  let hint = "";
  if (next === "error") hint = (extra && extra.error) || t("overview.error_hint");
  else if (next === "listening") {
    hint = config && config.wake_enabled ? t("overview.wake_hint") : "";
    if (config && config.push_to_talk.enabled)
      hint += (hint ? " " : "") + t("overview.ptt_hint", { key: config.push_to_talk.hotkey });
  } else if (next === "downloading") hint = t("overview.downloading");
  if (next === "downloading") setModelBusy(true);
  else if (next === "error") setModelBusy(false);
  $("stateHint").textContent = hint;
}

const fmtTime = (at) => new Date(at * 1000).toTimeString().slice(0, 8);

function renderHistory(entries) {
  const list = $("historyList");
  if (!entries.length) {
    list.innerHTML = `<div class="empty">${esc(t("overview.history_empty"))}</div>`;
    return;
  }
  list.innerHTML = entries
    .slice()
    .reverse()
    .map((e) => {
      const heard = e.text ? esc(e.text) : `<span class="d">${esc(t("overview.nothing_heard"))}</span>`;
      const res = e.matched
        ? `<span class="ok">${esc(e.matched)}</span>${e.argument ? ` <span class="bl">"${esc(e.argument)}"</span>` : ""}`
        : `<span class="no">${esc(t("overview.no_match"))}</span>`;
      return `<div class="e"><span class="ts">${fmtTime(e.at)}</span><span class="hd">${heard}</span><span class="ar">→</span>${res}<span class="sc">${(e.score || 0).toFixed(2)}</span></div>`;
    })
    .join("");
}

function pushHistory(entry) {
  history.push(entry);
  if (history.length > 40) history.shift();
  renderHistory(history);
}

function renderStats(stats) {
  if (!stats) return;
  $("statWake").textContent = stats.wake;
  $("statCommands").textContent = stats.commands;
  $("statRejected").textContent = stats.rejected;
}

function renderTimers() {
  const list = $("timerList");
  if (!timers.length) {
    list.innerHTML = `<div class="none">${esc(t("overview.no_timers"))}</div>`;
    return;
  }
  const now = Date.now() / 1000;
  list.innerHTML = timers
    .map((tm) => {
      const left = Math.max(0, Math.round(tm.ends_at - now));
      const mm = String(Math.floor(left / 60)).padStart(2, "0");
      const ss = String(left % 60).padStart(2, "0");
      return `<div class="t"><span>${esc(tm.label)}</span><b>${mm}:${ss}</b></div>`;
    })
    .join("");
}
setInterval(() => timers.length && renderTimers(), 1000);

function renderExamples() {
  const examples = config.stt.language === "de"
    ? ["wie spät ist es", "timer 5 minuten", "öffne rechner", "google wetter berlin", "lautstärke 30", "nächster song"]
    : ["what time is it", "timer 5 minutes", "open calculator", "google weather london", "volume 30", "next song"];
  $("examples").innerHTML = examples.map((x) => `<span>${esc(x)}</span>`).join("");
  $("examples").querySelectorAll("span").forEach((s) =>
    s.addEventListener("click", () => {
      $("tryInput").value = s.textContent;
      $("tryInput").focus();
    })
  );
}

const phraseHtml = (phrase) => esc(phrase).split(SLOT).join(`<span class="slot">{…}</span>`);

function valueLabel(cmd) {
  const v = cmd.value || "";
  if (OPTIONS[cmd.type]) return t(`${cmd.type}.${v}`);
  if (cmd.type === "app" && (!v || v === SLOT)) return t("commands.app_any");
  return v;
}

function renderCommands() {
  const list = $("commandList");
  const filter = $("cmdFilter").value.trim().toLowerCase();
  const typeFilter = $("cmdTypeFilter").value;
  list.innerHTML = "";
  let shown = 0;
  config.voice_commands.forEach((cmd, index) => {
    const hay = [cmd.command, ...(cmd.aliases || []), cmd.value].join(" ").toLowerCase();
    if (filter && !hay.includes(filter)) return;
    if (typeFilter && cmd.type !== typeFilter) return;
    list.appendChild(buildCommand(cmd, index, shown++));
  });
  if (!shown) list.innerHTML = `<div class="listempty">${esc(t("commands.empty"))}</div>`;
}

function field(label, control) {
  const wrap = document.createElement("label");
  wrap.className = "field";
  const span = document.createElement("span");
  span.textContent = label;
  wrap.append(span, control);
  return wrap;
}

function textInput(value, placeholder, onInput) {
  const input = document.createElement("input");
  input.type = "text";
  input.spellcheck = false;
  input.value = value;
  input.placeholder = placeholder;
  input.addEventListener("input", () => onInput(input.value));
  return input;
}

function buildCommand(cmd, index, order) {
  const el = document.createElement("div");
  el.className = "cmd" + (index === openIndex ? " open" : "") + (cmd.enabled === false ? " off" : "");
  el.style.setProperty("--i", Math.min(order, 30));

  const head = document.createElement("div");
  head.className = "head";
  const aliasCount = (cmd.aliases || []).filter(Boolean).length;
  head.innerHTML = `
    <span class="caret">›</span>
    <label class="tog"><input type="checkbox" ${cmd.enabled !== false ? "checked" : ""} /><span></span></label>
    <span class="phrase">„${phraseHtml(cmd.command || "…")}“</span>
    ${aliasCount ? `<span class="alias">+${aliasCount}</span>` : ""}
    <span class="chip">${esc(t("type." + cmd.type))}</span>
    <span class="val">${esc(valueLabel(cmd))}</span>`;
  const toggle = head.querySelector("input");
  head.querySelector(".tog").addEventListener("click", (e) => e.stopPropagation());
  toggle.addEventListener("change", () => {
    cmd.enabled = toggle.checked;
    el.classList.toggle("off", !cmd.enabled);
    save();
  });
  head.addEventListener("click", () => {
    openIndex = openIndex === index ? -1 : index;
    renderCommands();
  });
  el.appendChild(head);
  if (index !== openIndex) return el;

  const edit = document.createElement("div");
  edit.className = "edit";

  edit.appendChild(field(t("commands.phrase"), textInput(cmd.command || "", t("commands.phrase_ph"), (v) => {
    cmd.command = v;
    head.querySelector(".phrase").innerHTML = `„${phraseHtml(v || "…")}“`;
    testArg.hidden = !v.includes(SLOT);
    save();
  })));
  edit.appendChild(field(t("commands.aliases"), textInput((cmd.aliases || []).join(", "), t("commands.aliases_ph"), (v) => {
    cmd.aliases = v.split(",").map((s) => s.trim()).filter(Boolean);
    save();
  })));

  const type = document.createElement("select");
  TYPES.forEach((ty) => type.add(new Option(t("type." + ty), ty)));
  type.value = cmd.type;
  type.addEventListener("change", () => {
    cmd.type = type.value;
    cmd.value = OPTIONS[cmd.type] ? OPTIONS[cmd.type][0] : cmd.type === "app" || cmd.type === "text" ? SLOT : "";
    save();
    renderCommands();
  });
  edit.appendChild(field(t("commands.type"), type));
  edit.appendChild(field(t("commands.value"), buildValue(cmd, head)));

  const delay = document.createElement("input");
  delay.type = "number";
  delay.min = 0;
  delay.max = 30;
  delay.step = 0.5;
  delay.value = cmd.delay || 0;
  delay.addEventListener("input", () => {
    cmd.delay = Math.max(0, parseFloat(delay.value) || 0);
    save();
  });
  edit.appendChild(field(t("commands.delay"), delay));

  const help = document.createElement("div");
  help.className = "help";
  help.textContent = t("help." + cmd.type);
  edit.appendChild(field(" ", help));

  const acts = document.createElement("div");
  acts.className = "acts";
  const testArg = textInput("", t("commands.test_arg"), () => {});
  testArg.style.width = "200px";
  testArg.hidden = !(cmd.command || "").includes(SLOT);
  const test = document.createElement("button");
  test.className = "btn";
  test.innerHTML = `<span class="k">▶</span>${esc(t("commands.test"))}`;
  test.addEventListener("click", async () => {
    const res = await api().test_command(index, testArg.value || "");
    if (res.status === "needs-argument") toast(t("toast.test_needs_arg"), "error");
    else toast(t("toast.test_started"));
  });
  const del = document.createElement("button");
  del.className = "btn warn";
  del.textContent = t("commands.delete");
  del.addEventListener("click", () => {
    config.voice_commands.splice(index, 1);
    openIndex = -1;
    save(true);
    renderCommands();
  });
  const spacer = document.createElement("span");
  spacer.className = "grow";
  acts.append(testArg, test, spacer, del);
  edit.appendChild(acts);

  el.appendChild(edit);
  return el;
}

function buildValue(cmd, head) {
  const set = (v) => {
    cmd.value = v;
    head.querySelector(".val").textContent = valueLabel(cmd);
    save();
  };

  if (OPTIONS[cmd.type]) {
    const sel = document.createElement("select");
    OPTIONS[cmd.type].forEach((v) => sel.add(new Option(t(`${cmd.type}.${v}`), v)));
    sel.value = cmd.value || OPTIONS[cmd.type][0];
    sel.addEventListener("change", () => set(sel.value));
    return sel;
  }

  if (cmd.type === "hotkey") {
    const input = textInput(cmd.value || "", t("commands.record"), () => {});
    input.readOnly = true;
    input.className = "mono-hk";
    input.addEventListener("click", () => recordHotkey(input, (combo) => set(combo), () => t("commands.recording")));
    return input;
  }

  const wrap = document.createElement("div");
  wrap.className = "inl";
  const input = textInput(cmd.value || "", t("ph." + cmd.type), set);
  wrap.appendChild(input);

  if (cmd.type === "url") {
    const presets = document.createElement("select");
    presets.style.flex = "0 0 120px";
    presets.add(new Option(t("commands.preset"), ""));
    Object.keys(URL_PRESETS).forEach((k) => presets.add(new Option(k, k)));
    presets.addEventListener("change", () => {
      if (!presets.value) return;
      input.value = URL_PRESETS[presets.value];
      set(input.value);
      presets.value = "";
    });
    wrap.appendChild(presets);
  }
  if (["file", "folder", "run"].includes(cmd.type)) {
    const browse = document.createElement("button");
    browse.className = "btn";
    browse.textContent = t("commands.browse");
    browse.addEventListener("click", async (e) => {
      e.preventDefault();
      const path = await api().pick_path(cmd.type);
      if (path) {
        input.value = path;
        set(path);
      }
    });
    wrap.appendChild(browse);
  }
  return wrap;
}

function fillTypeFilter() {
  const sel = $("cmdTypeFilter");
  const current = sel.value;
  sel.innerHTML = "";
  sel.add(new Option(t("commands.all_types"), ""));
  TYPES.forEach((ty) => sel.add(new Option(t("type." + ty), ty)));
  sel.value = current;
}

function bindToggle(id, read, write) {
  const el = $(id);
  el.checked = Boolean(read());
  el.addEventListener("change", () => {
    write(el.checked);
    save();
  });
}

function bindValue(id, read, write, event = "change") {
  const el = $(id);
  el.value = read() ?? "";
  el.addEventListener(event, () => {
    write(el.value);
    save();
  });
}

function fillDevices() {
  const sel = $("inputDevice");
  sel.innerHTML = "";
  sel.add(new Option(t("voice.device_default"), ""));
  devices.forEach((d) => sel.add(new Option(d.name + (d.default ? " *" : ""), String(d.index))));
  sel.value = config.input_device === null || config.input_device === undefined ? "" : String(config.input_device);
  const current = devices.find((d) => String(d.index) === sel.value) || devices.find((d) => d.default);
  $("micName").textContent = current ? current.name.slice(0, 26) : "";
}

function paintOverlayRows() {
  const on = config.overlay.enabled;
  ["overlayPosition", "overlayScale", "overlayHideAfter", "overlayPreviewBtn", "overlayPlaceBtn", "overlayResetBtn"].forEach(
    (id) => ($(id).disabled = !on)
  );
  $("overlayCustomNote").hidden = !config.overlay.custom;
  $("overlayScaleValue").textContent = Math.round(config.overlay.scale * 100) + "%";
}

function wireVoice() {
  bindToggle("wakeToggle", () => config.wake_enabled, (v) => (config.wake_enabled = v));
  bindValue("sttLanguage", () => config.stt.language, (v) => {
    config.stt.language = v;
    renderExamples();
  });
  bindValue("whisperModel", () => config.stt.whisper_model, (v) => (config.stt.whisper_model = v));
  $("inputDevice").addEventListener("change", () => {
    const v = $("inputDevice").value;
    config.input_device = v === "" ? null : parseInt(v, 10);
    fillDevices();
    save();
  });
  bindValue("threshold", () => config.match_threshold, (v) => {
    config.match_threshold = parseFloat(v);
    $("thresholdValue").textContent = config.match_threshold.toFixed(2);
  }, "input");
  $("thresholdValue").textContent = config.match_threshold.toFixed(2);
  bindValue("commandTimeout", () => config.command_timeout, (v) => (config.command_timeout = parseFloat(v) || 8));
  bindValue("cooldown", () => config.cooldown, (v) => (config.cooldown = parseFloat(v) || 0));
  bindToggle("pttToggle", () => config.push_to_talk.enabled, (v) => {
    config.push_to_talk.enabled = v;
    $("pttHotkeyRow").hidden = !v;
  });
  $("pttHotkeyRow").hidden = !config.push_to_talk.enabled;
  $("pttHotkey").value = config.push_to_talk.hotkey;
  $("pttHotkey").addEventListener("click", () =>
    recordHotkey($("pttHotkey"), (combo) => {
      config.push_to_talk.hotkey = combo;
      save();
    }, () => t("commands.recording"))
  );
  bindValue("voiceReply", () => config.voice_reply, (v) => (config.voice_reply = v));
  bindToggle("soundToggle", () => config.sound_enabled, (v) => (config.sound_enabled = v));
}

function wireDisplay() {
  bindToggle("overlayToggle", () => config.overlay.enabled, (v) => {
    config.overlay.enabled = v;
    paintOverlayRows();
  });
  bindValue("overlayPosition", () => config.overlay.position, (v) => {
    config.overlay.position = v;
    config.overlay.custom = false;
    paintOverlayRows();
  });
  bindValue("overlayScale", () => config.overlay.scale, (v) => {
    config.overlay.scale = parseFloat(v);
    paintOverlayRows();
  }, "input");
  bindValue("overlayHideAfter", () => config.overlay.hide_after, (v) => (config.overlay.hide_after = parseFloat(v) || 3));
  bindToggle("coverToggle", () => config.overlay.show_cover, (v) => (config.overlay.show_cover = v));
  $("overlayPreviewBtn").addEventListener("click", () => api().preview_overlay());
  $("overlayPlaceBtn").addEventListener("click", async () => {
    const res = await api().start_overlay_placement();
    if (res.status === "ok") {
      toast(t("toast.placement_on"));
      api().hide_window();
    }
  });
  $("overlayResetBtn").addEventListener("click", () => {
    Object.assign(config.overlay, { custom: false, x: null, y: null, position: "bottom-center", scale: 1 });
    $("overlayPosition").value = "bottom-center";
    $("overlayScale").value = 1;
    paintOverlayRows();
    save(true);
  });
  paintOverlayRows();
}

function wireMusic() {
  bindValue("spotifyClientId", () => config.spotify.client_id, (v) => (config.spotify.client_id = v.trim()), "input");
  $("spotifyConnectBtn").addEventListener("click", async () => {
    await api().save_config(config);
    const res = await api().connect_spotify();
    if (res.status === "error") toast(t("music.need_client_id"), "error");
    else toast(t("music.check_browser"));
  });
  $("spotifyDisconnectBtn").addEventListener("click", async () => {
    await api().disconnect_spotify();
    refreshSpotify();
  });
  $("spotifyDashboardBtn").addEventListener("click", () => api().open_external("https://developer.spotify.com/dashboard"));
}

function wireSystem() {
  $("autostartToggle").addEventListener("change", async (e) => {
    const res = await api().set_autostart(e.target.checked);
    e.target.checked = res.enabled;
    if (!res.supported) toast(t("setting.autostart_unsupported"), "error");
  });
  bindToggle("notifyToggle", () => config.notifications_enabled, (v) => (config.notifications_enabled = v));
  bindValue("uiLanguage", () => config.ui_language, (v) => {
    config.ui_language = v;
    I18n.setLanguage(v);
    rerender();
  });
  $("checkUpdateBtn").addEventListener("click", () => checkUpdates(true));
  $("updateBtn").addEventListener("click", startUpdate);
  $("openLogsBtn").addEventListener("click", () => api().open_logs());
  $("openConfigBtn").addEventListener("click", () => api().open_config_folder());
  $("repoBtn").addEventListener("click", () => api().open_external("https://github.com/vxnsin/Okay-Garmin"));
  $("authorLink").addEventListener("click", (e) => {
    e.preventDefault();
    api().open_external("https://vensin.dev");
  });
  $("uninstallBtn").addEventListener("click", async () => {
    const res = await api().uninstall();
    if (res.status !== "ok") toast(t("toast.uninstall_unavailable"), "error");
  });
  $("quitBtn").addEventListener("click", () => api().quit_app());
}

function wireOverview() {
  $("pauseBtn").addEventListener("click", async () => {
    const status = await api().get_status();
    await api().set_paused(!status.paused);
  });
  $("modelDownloadBtn").addEventListener("click", async () => {
    setModelBusy(true);
    $("modelProgress").hidden = false;
    $("modelProgress").classList.add("indet");
    await api().download_models();
  });
  $("tryForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("tryInput").value.trim();
    if (!text) return;
    const res = await api().simulate(text);
    $("tryResult").innerHTML = res.matched
      ? `<b>✓</b> ${esc(res.matched)}${res.argument ? ` <span class="bl">"${esc(res.argument)}"</span>` : ""} <span class="d">(${res.score.toFixed(2)})</span>`
      : `<span class="d">✗ ${esc(t("overview.no_match"))} (${res.score.toFixed(2)})</span>`;
  });
  $("cmdFilter").addEventListener("input", renderCommands);
  $("cmdTypeFilter").addEventListener("change", renderCommands);
  $("addCommandBtn").addEventListener("click", () => {
    config.voice_commands.unshift({ command: "", aliases: [], type: "hotkey", value: "", delay: 0, enabled: true });
    openIndex = 0;
    $("cmdFilter").value = "";
    $("cmdTypeFilter").value = "";
    renderCommands();
    const first = document.querySelector(".cmd.open input[type=text]");
    if (first) first.focus();
  });
  $("restoreCmdsBtn").addEventListener("click", async () => {
    const res = await api().add_default_commands();
    config = await api().get_config();
    renderCommands();
    toast(t("toast.defaults_added", { n: res.added }));
  });
  $("minBtn").addEventListener("click", () => api().minimize_window());
  $("closeBtn").addEventListener("click", () => api().hide_window());
  document.querySelectorAll("#nav .ws").forEach((b) => b.addEventListener("click", () => showPage(b.dataset.page)));
  document.addEventListener("keydown", (e) => {
    if (e.target.matches("input, select, textarea") || e.ctrlKey || e.altKey || e.metaKey) return;
    const pages = [...document.querySelectorAll("#nav .ws")];
    const n = parseInt(e.key, 10);
    if (n >= 1 && n <= pages.length) showPage(pages[n - 1].dataset.page);
  });
}

async function refreshSpotify() {
  const s = await api().get_spotify_status();
  $("spotifyBadge").textContent = s.connected ? "● " + t("music.connected") : "○ " + t("music.not_connected");
  $("spotifyBadge").className = "r" + (s.connected ? " b" : "");
  $("spotifyStatusText").textContent = s.connected ? t("music.connected_desc", { user: s.user || "" }) : t("music.not_connected_desc");
  $("spotifyConnectBtn").hidden = s.connected;
  $("spotifyDisconnectBtn").hidden = !s.connected;
}

async function checkUpdates(manual) {
  $("updateState").textContent = t("system.checking");
  updateInfo = await api().get_version();
  renderUpdate(manual);
}

function renderUpdate(manual) {
  const info = updateInfo;
  if (!info) return;
  $("aboutVersion").textContent = info.current;
  $("aboutLatest").textContent = info.checked ? info.latest : "–";
  $("updateBtn").hidden = !info.update_available;
  $("navUpdate").hidden = !info.update_available;
  $("updateState").textContent = !info.checked
    ? t("system.offline")
    : info.update_available ? t("system.update_available", { v: info.latest }) : t("system.up_to_date");
  if (manual && info.checked && !info.update_available) toast(t("system.up_to_date"));
}

async function startUpdate() {
  $("updateBtn").disabled = true;
  $("updateBox").hidden = false;
  $("updateText").textContent = t("system.downloading");
  const res = await api().start_update();
  if (res.status !== "started") {
    $("updateBtn").disabled = false;
    toast(t("toast.update_failed") + (res.reason ? ": " + res.reason : ""), "error");
  }
}

// Hide the download button while a download is running (startup auto-download or manual).
function setModelBusy(busy) {
  const btn = $("modelDownloadBtn");
  btn.hidden = busy;
  btn.disabled = busy;
  const title = $("modelBannerTitle");
  title.dataset.i18n = busy ? "overview.models_loading" : "overview.models";
  title.textContent = t(title.dataset.i18n);
}

function renderModels(status) {
  const missing = [];
  if (!status.vosk.available) missing.push(`vosk ${status.vosk.language} (~${status.vosk.size_mb} MB)`);
  if (!status.whisper.available) missing.push(`whisper ${status.whisper.size} (~${status.whisper.size_mb} MB)`);
  $("modelBanner").hidden = !missing.length;
  $("modelBannerText").textContent = t("overview.models_missing", { list: missing.join(", ") });
}

window.ogEvent = function (ev) {
  switch (ev.type) {
    case "level":
      lastLevel = ev.level;
      if (meter) meter.set(ev.level);
      break;
    case "state":
      renderState(ev.state, ev);
      break;
    case "transcript":
      pushHistory(ev);
      break;
    case "stats":
      renderStats(ev.stats);
      break;
    case "timers":
      timers = ev.timers || [];
      renderTimers();
      break;
    case "timer_done":
      toast(t("toast.timer_done", { label: ev.label }));
      break;
    case "model_progress":
      setModelBusy(true);
      $("modelBanner").hidden = false;
      $("modelProgress").hidden = false;
      $("modelProgress").classList.toggle("indet", ev.stage === "whisper" && ev.progress < 1);
      $("modelProgress").firstElementChild.style.width = Math.round(ev.progress * 100) + "%";
      $("modelBannerText").textContent = ev.message;
      break;
    case "models_ready":
      $("modelBanner").hidden = true;
      toast(t("toast.models_ready"));
      break;
    case "model_error":
      setModelBusy(false);
      toast(t("toast.model_error") + ": " + ev.error, "error");
      break;
    case "update_info":
      updateInfo = { ...ev };
      renderUpdate(false);
      break;
    case "update_progress":
      $("updateBox").hidden = false;
      $("updateProgress").firstElementChild.style.width = Math.round(ev.progress * 100) + "%";
      $("updateText").textContent =
        ev.stage === "verify" ? t("system.verifying")
        : ev.stage === "launch" ? t("system.launching")
        : t("system.downloading") + " " + Math.round(ev.progress * 100) + "%";
      break;
    case "update_error":
      $("updateBtn").disabled = false;
      toast(t("toast.update_failed") + ": " + ev.error, "error");
      break;
    case "spotify_connected":
      toast(t("music.connected"));
      refreshSpotify();
      break;
    case "spotify_auth_error":
      toast(t("music.connect_failed") + ": " + ev.error, "error");
      break;
    case "executed":
      if (!ev.ok && ev.subtitle === "not-found") toast(t("toast.app_not_found", { name: ev.title }), "error");
      break;
    case "placement_ended":
      config.overlay.custom = true;
      paintOverlayRows();
      break;
  }
};

setInterval(() => {
  if (wordmark && $("page-overview").classList.contains("on") && !document.hidden) {
    wordmark.level(ACTIVE.has(state) ? Math.max(lastLevel, 0.25) : lastLevel);
  }
}, 90);

function rerender() {
  fillTypeFilter();
  fillDevices();
  renderCommands();
  renderHistory(history);
  renderTimers();
  renderExamples();
  renderState(state);
  renderUpdate(false);
  refreshSpotify();
  document.querySelectorAll("h1[data-title]").forEach((h1) => (h1.textContent = t(h1.dataset.title)));
}

async function boot() {
  await I18n.load();
  config = await api().get_config();
  I18n.setLanguage(config.ui_language);
  devices = await api().get_devices();

  Mosaic.noise($("bg"));
  buildWordmark();
  meter = Mosaic.meter($("meter"), { w: 34, h: 7, cell: 8 });

  fillTypeFilter();
  fillDevices();
  wireOverview();
  wireVoice();
  wireDisplay();
  wireMusic();
  wireSystem();
  renderCommands();
  renderExamples();
  document.querySelectorAll("h1[data-title]").forEach((h1) => (h1.textContent = t(h1.dataset.title)));

  const info = await api().get_app_info();
  $("barVersion").textContent = info.version;
  $("aboutVersion").textContent = info.version;
  $("aboutConfig").textContent = info.config_path;
  $("aboutLogs").textContent = info.log_path;
  $("uninstallBtn").hidden = !info.frozen;
  if (!info.frozen) $("autostartDesc").textContent = t("setting.autostart_unsupported");
  $("autostartToggle").checked = await api().get_autostart();

  const status = await api().get_status();
  renderState(status.state, status);
  history.push(...status.history);
  renderHistory(history);
  renderStats(status.stats);
  timers = status.timers || [];
  renderTimers();
  renderModels(await api().get_models_status());
  refreshSpotify();
  checkUpdates(false);
  window.addEventListener("resize", () => $("page-overview").classList.contains("on") && buildWordmark());
}

const reportError = (msg) => window.pywebview && window.pywebview.api && window.pywebview.api.log_error(String(msg));
window.addEventListener("error", (e) => reportError(`${e.message} @ ${e.filename}:${e.lineno}`));
window.addEventListener("unhandledrejection", (e) => reportError(e.reason && e.reason.stack ? e.reason.stack : e.reason));
window.addEventListener("pywebviewready", boot);
