/* ======================================================================= *
 *  Superior LMS Suite — frontend logic
 * ======================================================================= */

const $  = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

const state = {
  authed: false,
  username: null,
  scraping: false,
  scrapeType: "theory",
  scrapeWhat: "1",
  checkType: "theory",
  renameType: "theory",
  proposals: [],
  logCount: 0,
  consoleSeen: 0,
  erpAuthed: false,
  erpClasses: [],
  erpSelected: new Set(),
};

function escapeHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ----------------------------------------------------------------------- *
 *  Backend bridge — calls the local HTTP server (server.py)
 * ----------------------------------------------------------------------- */
async function call(method, ...args) {
  try {
    const res = await fetch("/api/" + method, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(args),
    });
    return await res.json();
  } catch (e) {
    console.error(method, e);
    showToast("error", "Connection error: " + e);
    return { ok: false, error: String(e) };
  }
}

/* Poll the backend for streamed log / progress / completion events. */
let _draining = false;
async function drainLoop() {
  if (_draining) return;
  _draining = true;
  try {
    const res = await fetch("/api/drain", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "[]",
    });
    const data = await res.json();
    if (data && data.events) {
      for (const ev of data.events) {
        const fn = window[ev.fn];
        if (typeof fn === "function") fn(ev.payload);
      }
    }
  } catch (e) {
    /* transient — ignore */
  } finally {
    _draining = false;
  }
}

/* ----------------------------------------------------------------------- *
 *  Global functions called FROM Python (evaluate_js)
 * ----------------------------------------------------------------------- */
window.pushLog = function (payload) {
  const body = $("#console-body");
  const line = document.createElement("div");
  line.className = "log-line log-" + (payload.level || "info");
  const t = new Date();
  const time = [t.getHours(), t.getMinutes(), t.getSeconds()]
    .map((n) => String(n).padStart(2, "0")).join(":");
  line.innerHTML = `<span class="log-time">${time}</span><span class="log-msg"></span>`;
  line.querySelector(".log-msg").textContent = payload.message || "";
  body.appendChild(line);
  body.scrollTop = body.scrollHeight;

  // live indicator + unseen badge
  const dot = $("#live-dot");
  dot.classList.add("active");
  clearTimeout(window.__liveT);
  window.__liveT = setTimeout(() => dot.classList.remove("active"), 1200);

  state.logCount++;
  if ($("#console").classList.contains("collapsed")) {
    state.consoleSeen++;
    updateConsoleBadge();
  }
};

window.pushEvent = function (payload) {
  if (payload.type === "progress") {
    setProgress(payload.current, payload.total, payload.label);
  }
};

/* Completion signal for async (threaded) backend operations.
   Backend calls window.pushDone({action, ...result}); JS awaits it. */
const _pending = {};
const _doneBuffer = {};
window.pushDone = function (payload) {
  const action = payload && payload.action;
  if (!action) return;
  if (_pending[action]) {
    const cb = _pending[action];
    delete _pending[action];
    cb(payload);
  } else {
    _doneBuffer[action] = payload; // arrived before anyone awaited it
  }
};
function awaitDone(action, timeoutMs = 120000) {
  return new Promise((resolve) => {
    if (_doneBuffer[action]) {
      const p = _doneBuffer[action];
      delete _doneBuffer[action];
      resolve(p);
      return;
    }
    let settled = false;
    const finish = (p) => { if (!settled) { settled = true; resolve(p); } };
    _pending[action] = finish;
    if (timeoutMs) {
      setTimeout(() => {
        if (_pending[action] === finish) delete _pending[action];
        finish({ ok: false, timedOut: true,
                 error: "Timed out waiting for the operation to finish." });
      }, timeoutMs);
    }
  });
}

function updateConsoleBadge() {
  const badge = $("#console-badge");
  badge.textContent = state.consoleSeen;
  badge.style.display = state.consoleSeen > 0 ? "grid" : "none";
}

/* ----------------------------------------------------------------------- *
 *  Toasts
 * ----------------------------------------------------------------------- */
const TOAST_ICONS = {
  success: '<path d="M20 6 9 17l-5-5"/>',
  error:   '<path d="M18 6 6 18M6 6l12 12"/>',
  warn:    '<path d="M12 9v4m0 4h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
  info:    '<path d="M12 16v-4m0-4h.01"/><circle cx="12" cy="12" r="9"/>',
};
function showToast(level, message, timeout = 4200) {
  const wrap = $("#toasts");
  const el = document.createElement("div");
  el.className = "toast " + level;
  el.innerHTML =
    `<span class="t-ic"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${TOAST_ICONS[level] || TOAST_ICONS.info}</svg></span>` +
    `<span class="t-txt"></span>`;
  el.querySelector(".t-txt").textContent = message;
  wrap.appendChild(el);
  setTimeout(() => {
    el.classList.add("out");
    setTimeout(() => el.remove(), 300);
  }, timeout);
}

/* ----------------------------------------------------------------------- *
 *  Loader + modal
 * ----------------------------------------------------------------------- */
function showLoader(text, sub = "") {
  $("#loader-text").textContent = text;
  $("#loader-sub").textContent = sub;
  $("#loader").classList.remove("hidden");
}
function hideLoader() { $("#loader").classList.add("hidden"); }

function confirmModal(title, body, confirmLabel = "Confirm") {
  return new Promise((resolve) => {
    $("#modal-title").textContent = title;
    $("#modal-body").textContent = body;
    $("#modal-confirm").textContent = confirmLabel;
    $("#modal").classList.remove("hidden");
    const done = (val) => {
      $("#modal").classList.add("hidden");
      $("#modal-confirm").onclick = null;
      $("#modal-cancel").onclick = null;
      resolve(val);
    };
    $("#modal-confirm").onclick = () => done(true);
    $("#modal-cancel").onclick = () => done(false);
  });
}

/* ----------------------------------------------------------------------- *
 *  Console dock controls
 * ----------------------------------------------------------------------- */
function openConsole() {
  const c = $("#console");
  c.classList.remove("collapsed");
  state.consoleSeen = 0;
  updateConsoleBadge();
}
function collapseConsole() {
  const c = $("#console");
  c.classList.add("collapsed");
  c.classList.remove("expanded");
}
function toggleConsole(forceOpen) {
  const c = $("#console");
  if (forceOpen || c.classList.contains("collapsed")) openConsole();
  else collapseConsole();
}
function bindConsole() {
  // topbar button, the whole header bar, and the chevron all toggle open/closed
  $("#console-toggle").onclick = () => toggleConsole();
  $("#console-head").onclick = (e) => {
    if (e.target.closest("#console-clear")) return; // let Clear do its thing
    toggleConsole();
  };
  $("#console-clear").onclick = (e) => {
    e.stopPropagation();
    $("#console-body").innerHTML = "";
    state.logCount = 0;
  };
}

/* ----------------------------------------------------------------------- *
 *  Navigation
 * ----------------------------------------------------------------------- */
const PAGE_META = {
  scraper: ["Course Scraper", "Download quizzes, assignments & tasks straight into tidy folders."],
  checker: ["Folder Checker", "Verify every required folder and file count for a course."],
  rename:  ["Folder Rename", "Clean up messy folder names to their correct standard form."],
  erp:     ["ERP Automation", "Automate assessment setup on the Superior ERP."],
};
function switchView(view) {
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.add("hidden"));
  $("#view-" + view).classList.remove("hidden");
  $("#page-title").textContent = PAGE_META[view][0];
  $("#page-sub").textContent = PAGE_META[view][1];
  if (view === "erp") refreshErpAuth();
}

/* ----------------------------------------------------------------------- *
 *  Segmented controls (generic)
 * ----------------------------------------------------------------------- */
function bindSeg(id, onChange) {
  $$("#" + id + " .seg-btn").forEach((btn) => {
    btn.onclick = () => {
      $$("#" + id + " .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      onChange(btn.dataset.val);
    };
  });
}

/* ----------------------------------------------------------------------- *
 *  Auth UI
 * ----------------------------------------------------------------------- */
function enterApp() {
  $("#login-screen").classList.add("hidden");
  $("#app-shell").classList.remove("hidden");
  refreshAuthUI();
}
function refreshAuthUI() {
  const pill = $("#auth-pill");
  const name = state.username ? displayName(state.username) : "Guest";
  if (state.authed) {
    pill.classList.add("online");
    $("#auth-text").textContent = "Signed in";
    $("#user-name").textContent = name;
    $("#user-role").textContent = state.username;
    $("#user-avatar").textContent = name.charAt(0).toUpperCase();
    $("#user-role").title = state.username;
    $("#logout-label").textContent = "Sign out";
    $("#scraper-locked").classList.add("hidden");
  } else {
    pill.classList.remove("online");
    $("#auth-text").textContent = "Offline";
    $("#user-name").textContent = "Guest";
    $("#user-role").textContent = "Not signed in";
    $("#user-avatar").textContent = "?";
    $("#logout-label").textContent = "Sign in";
    $("#scraper-locked").classList.remove("hidden");
  }
}
function displayName(username) {
  const local = (username || "").split("@")[0];
  const first = local.split(".")[0] || "User";
  return first.charAt(0).toUpperCase() + first.slice(1);
}

async function doLogin(e) {
  if (e) e.preventDefault();
  const username = $("#username").value.trim();
  const password = $("#password").value;
  const remember = $("#remember").checked;
  $("#login-error").textContent = "";
  if (!username || !password) {
    $("#login-error").textContent = "Please enter your username and password.";
    return;
  }
  showLoader("Signing you in…",
    "A Chrome window will open to verify your LMS session — first launch can take 10–20 seconds. Please wait.");

  const donePromise = awaitDone("login", 180000); // register before calling (no race)
  const start = await call("login", username, password, remember);
  if (start && start.ok === false) {           // immediate validation error
    hideLoader();
    $("#login-error").textContent = start.error || "Login failed.";
    showToast("error", start.error || "Login failed.");
    return;
  }

  const res = await donePromise;               // resolved by window.pushDone
  hideLoader();
  if (res.ok) {
    state.authed = true;
    state.username = res.username || username;
    showToast("success", `Welcome, ${res.name || displayName(username)}!`);
    enterApp();
  } else {
    $("#login-error").textContent = res.error || "Login failed. Please try again.";
    showToast("error", res.error || "Login failed.");
  }
}

async function doLogout() {
  if (state.authed) {
    await call("logout");
    state.authed = false;
    state.username = null;
    refreshAuthUI();
    showToast("info", "Signed out.");
  }
  $("#app-shell").classList.add("hidden");
  $("#login-screen").classList.remove("hidden");
}

/* ----------------------------------------------------------------------- *
 *  Folder pickers
 * ----------------------------------------------------------------------- */
async function pickInto(inputId) {
  const res = await call("pick_folder");
  if (res.ok && res.path) {
    $("#" + inputId).value = res.path;
    return res.path;
  }
  return null;
}

/* ----------------------------------------------------------------------- *
 *  Progress ring
 * ----------------------------------------------------------------------- */
const RING_CIRC = 2 * Math.PI * 52; // 326.7
function setProgress(current, total, label) {
  const pct = total > 0 ? Math.min(100, Math.round((current / total) * 100)) : 0;
  $("#ring-fg").style.strokeDashoffset = RING_CIRC * (1 - pct / 100);
  $("#ring-pct").textContent = pct + "%";
  $("#ring-count").textContent = `${current} / ${total}`;
  if (label) $("#run-status").textContent = current >= total && total > 0
    ? "Completed" : `Working on ${label}…`;
}
function resetProgress() {
  setProgress(0, 0, "");
  $("#run-status").textContent = "Idle — ready when you are.";
}

/* ----------------------------------------------------------------------- *
 *  SCRAPER
 * ----------------------------------------------------------------------- */
// "What to scrape" options per course type. Values are sent as scrapeChoice.
const SCRAPE_OPTIONS = {
  theory: [["1", "Quiz"], ["2", "Assignment"], ["3", "Mid term"], ["final", "Final"]],
  lab: [["labtask", "Lab Task"], ["final", "Final"]],
};
function renderScrapeWhat(type) {
  const seg = $("#scrape-what");
  const opts = SCRAPE_OPTIONS[type] || SCRAPE_OPTIONS.theory;
  seg.innerHTML = opts
    .map((o, i) => `<button class="seg-btn${i === 0 ? " active" : ""}" data-val="${o[0]}">${o[1]}</button>`)
    .join("");
  state.scrapeWhat = opts[0][0];
  $$("#scrape-what .seg-btn").forEach((btn) => {
    btn.onclick = () => {
      $$("#scrape-what .seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.scrapeWhat = btn.dataset.val;
    };
  });
}

function bindScraper() {
  bindSeg("scrape-course-type", (val) => {
    state.scrapeType = val;
    renderScrapeWhat(val);
  });
  renderScrapeWhat("theory"); // initial

  $("#scrape-rename").onchange = (e) =>
    $("#rename-fields").classList.toggle("hidden", !e.target.checked);

  $("#scrape-pick").onclick = () => pickInto("scrape-folder");
  $("#goto-login").onclick = () => doLogout();

  $("#scrape-start").onclick = startScrape;
  $("#scrape-stop").onclick = async () => {
    await call("cancel_scrape");
    $("#run-status").textContent = "Cancelling…";
  };
}

async function startScrape() {
  if (!state.authed) {
    showToast("warn", "Please sign in first to use the scraper.");
    return;
  }
  const folder = $("#scrape-folder").value.trim();
  if (!folder) { showToast("warn", "Please choose a download folder."); return; }

  const options = {
    courseType: state.scrapeType,
    scrapeChoice: state.scrapeWhat,
    searchQuery: $("#scrape-query").value.trim(),
    downloadRoot: folder,
    hasFolder: $("#scrape-hasfolder").checked,
    renameFiles: $("#scrape-rename").checked,
    section: $("#lbl-section").value,
    session: $("#lbl-session").value,
    subject: $("#lbl-subject").value,
    department: $("#lbl-dept").value,
  };

  state.scraping = true;
  $("#scrape-start").classList.add("hidden");
  $("#scrape-stop").classList.remove("hidden");
  toggleConsole(true);
  resetProgress();
  $("#run-status").textContent = "Starting…";

  const donePromise = awaitDone("scrape", 3600000); // up to 1h for a big scrape
  const start = await call("start_scrape", options);
  let res;
  if (start && start.ok === false) {
    res = start;                                // immediate validation error
  } else {
    res = await donePromise;                    // resolved by window.pushDone
  }

  state.scraping = false;
  $("#scrape-start").classList.remove("hidden");
  $("#scrape-stop").classList.add("hidden");

  if (res.ok) {
    $("#run-status").textContent = `Done — ${res.total} item(s) processed.`;
    showToast("success", `Scraping complete — ${res.total} item(s) saved.`, 6000);
    const open = await confirmModal("All done",
      `Downloaded ${res.total} item(s) into your folder. Open it now?`, "Open folder");
    if (open) call("open_path", folder);
  } else if (res.cancelled) {
    $("#run-status").textContent = "Cancelled.";
    showToast("warn", "Scraping cancelled.");
  } else {
    $("#run-status").textContent = "Stopped — " + (res.error || "an error occurred.");
    showToast("error", res.error || "Scraping failed. Check the log.");
  }
}

/* ----------------------------------------------------------------------- *
 *  FOLDER CHECKER
 * ----------------------------------------------------------------------- */
function bindChecker() {
  bindSeg("check-course-type", (val) => (state.checkType = val));
  $("#check-pick").onclick = () => pickInto("check-folder");
  $("#check-run").onclick = runCheck;
  $("#check-fix").onclick = fixFolders;
}

async function runCheck() {
  const folder = $("#check-folder").value.trim();
  if (!folder) { showToast("warn", "Please choose a folder to check."); return; }
  showLoader("Scanning folder…", "Reading folders and counting files.");
  const res = await call("check_folder", folder, state.checkType);
  hideLoader();
  if (!res.ok) { showToast("error", res.error || "Check failed."); return; }
  renderCheck(res.report, res.issues);
  if (res.issues === 0) showToast("success", "Everything is in place.");
  else showToast("warn", `${res.issues} issue(s) found.`);
}

async function fixFolders() {
  const folder = $("#check-folder").value.trim();
  if (!folder) return;
  showLoader("Creating missing folders…");
  const res = await call("create_missing", folder, state.checkType);
  hideLoader();
  if (res.ok) {
    renderCheck(res.report, res.issues);
    showToast("success", "Missing folders created.");
  }
}

function iconFolder() {
  return '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>';
}

function renderCheck(report, issues) {
  $("#check-empty").classList.add("hidden");
  $("#check-results").classList.remove("hidden");

  // ---- stats ----
  const okFolders = report.simple_details.length +
    (report.lab_task_details.length ? 1 : 0) +
    new Set(report.numbered_details.map((d) => d[0])).size;
  const missing = report.missing_folders.length + report.missing_subfolders.length;
  const lowCount = report.insufficient_files.length + report.subfolder_issues.length;

  $("#check-stats").innerHTML = `
    <div class="stat info"><div class="num">${okFolders}</div><div class="lbl">Folders found</div></div>
    <div class="stat ${missing ? "err" : "ok"}"><div class="num">${missing}</div><div class="lbl">Missing</div></div>
    <div class="stat ${lowCount ? "warn" : "ok"}"><div class="num">${lowCount}</div><div class="lbl">Too few files</div></div>
    <div class="stat ${issues ? "warn" : "ok"}"><div class="num">${issues || "0"}</div><div class="lbl">Total issues</div></div>`;

  // ---- tree ----
  const tree = $("#check-tree");
  tree.innerHTML = "";
  const addNode = (label, count, files, low) => {
    const group = document.createElement("div");
    group.className = "tree-group";
    group.innerHTML =
      `<div class="tree-node ${low ? "low" : ""}"><span class="t-ico">${iconFolder()}</span>` +
      `<span class="t-name"></span><span class="t-count">${count} file(s)</span></div>`;
    group.querySelector(".t-name").textContent = label;
    if (files && files.length) {
      const fl = document.createElement("div");
      fl.className = "tree-files";
      files.forEach((f) => {
        const d = document.createElement("div");
        d.className = "tree-file";
        d.textContent = f;
        fl.appendChild(d);
      });
      group.appendChild(fl);
    } else {
      const d = document.createElement("div");
      d.className = "tree-files";
      d.innerHTML = '<div class="tree-file empty">empty</div>';
      group.appendChild(d);
    }
    tree.appendChild(group);
  };

  report.simple_details.forEach(([label, path, files]) => addNode(label, files.length, files, false));
  report.lab_task_details.forEach(([name, files]) => addNode(name, files.length, files, files.length < 5));
  report.numbered_details.forEach(([label, sub, files]) => addNode(sub, files.length, files, false));
  if (!tree.children.length) tree.innerHTML = '<div class="tree-file empty" style="padding:14px">No folders found in this location.</div>';

  // ---- issues ----
  const iw = $("#check-issues");
  iw.innerHTML = "";
  const warnIco = '<svg class="i-ico" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 9v4m0 4h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>';
  const missIco = '<svg class="i-ico" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg>';

  const addIssue = (cls, ico, html) => {
    const d = document.createElement("div");
    d.className = "issue " + cls;
    d.innerHTML = ico + "<div>" + html + "</div>";
    iw.appendChild(d);
  };
  report.missing_folders.forEach((f) => addIssue("missing", missIco, `Missing folder: <strong>${f}</strong>`));
  report.missing_subfolders.forEach((f) => addIssue("missing", missIco, `Missing sub-folder: <strong>${f}</strong>`));
  report.insufficient_files.forEach(([l, exp, got]) => addIssue("count", warnIco, `<strong>${l}</strong> — expected ${exp}, found ${got}`));
  report.subfolder_issues.forEach(([n, exp, got]) => addIssue("count", warnIco, `<strong>${n}</strong> — expected ${exp}, found ${got}`));

  $("#check-fix").style.display = (report.missing_folders.length || report.missing_subfolders.length) ? "inline-flex" : "none";

  if (!iw.children.length) {
    iw.innerHTML =
      '<div class="issue-clear"><div class="ic-badge"><svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg></div>' +
      "<h4>All checks passed</h4><p>Every required folder and file count is present.</p></div>";
  }
}

/* ----------------------------------------------------------------------- *
 *  FOLDER RENAME
 * ----------------------------------------------------------------------- */
function bindRename() {
  bindSeg("rename-course-type", (val) => (state.renameType = val));
  $("#rename-pick").onclick = () => pickInto("rename-folder");
  $("#rename-scan").onclick = scanRenames;
  $("#rename-apply").onclick = applyRenames;
  $("#rename-toggle-all").onclick = toggleAllRenames;
}

async function scanRenames() {
  const folder = $("#rename-folder").value.trim();
  if (!folder) { showToast("warn", "Please choose a folder to scan."); return; }
  showLoader("Scanning folder names…");
  const res = await call("preview_renames", folder, state.renameType);
  hideLoader();
  if (!res.ok) { showToast("error", res.error || "Scan failed."); return; }
  state.proposals = res.proposals || [];
  renderRenames();
  if (!state.proposals.length) showToast("success", "All folder names already look correct.");
  else showToast("info", `${state.proposals.length} rename suggestion(s).`);
}

function renderRenames() {
  const list = $("#rename-list");
  $("#rename-count").textContent = state.proposals.length;
  if (!state.proposals.length) {
    $("#rename-results").classList.add("hidden");
    $("#rename-empty").classList.remove("hidden");
    $("#rename-empty").querySelector("h4").textContent = "Nothing to rename";
    $("#rename-empty").querySelector("p").textContent = "All folder names in this location already match the standard.";
    return;
  }
  $("#rename-empty").classList.add("hidden");
  $("#rename-results").classList.remove("hidden");
  list.innerHTML = "";
  const arrow = '<svg class="rn-arrow" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  state.proposals.forEach((p, i) => {
    const item = document.createElement("div");
    item.className = "rn-item on";
    item.dataset.idx = i;
    item.innerHTML =
      `<span class="rn-check"></span>` +
      `<div class="rn-body"><span class="rn-from"></span>${arrow}<span class="rn-to"></span>` +
      `<span class="rn-parent">in ${p.parent}</span></div>`;
    item.querySelector(".rn-from").textContent = p.from;
    item.querySelector(".rn-to").textContent = p.to;
    item.onclick = () => item.classList.toggle("on");
    list.appendChild(item);
  });
}

function toggleAllRenames() {
  const items = $$("#rename-list .rn-item");
  const anyOff = items.some((i) => !i.classList.contains("on"));
  items.forEach((i) => i.classList.toggle("on", anyOff));
  $("#rename-toggle-all").textContent = anyOff ? "Deselect all" : "Select all";
}

async function applyRenames() {
  const selected = $$("#rename-list .rn-item.on").map((i) => state.proposals[+i.dataset.idx]);
  if (!selected.length) { showToast("warn", "Select at least one folder to rename."); return; }
  const ok = await confirmModal("Apply renames?",
    `${selected.length} folder(s) will be renamed to their standard names.`, "Rename");
  if (!ok) return;
  showLoader("Renaming folders…");
  const res = await call("apply_renames", selected);
  hideLoader();
  if (res.ok) {
    showToast("success", `Renamed ${res.renamed}, skipped ${res.skipped}.`);
    scanRenames(); // re-scan to refresh the list
  }
}

/* ----------------------------------------------------------------------- *
 *  ERP AUTOMATION
 * ----------------------------------------------------------------------- */
const WT_KEYS = ["midterm", "final", "quiz", "assignment",
                 "presentation", "project", "viva", "classParticipation"];

function bindErp() {
  $("#erp-signin-btn").onclick = openErpLogin;
  $("#erp-login-cancel").onclick = () => $("#erp-login-modal").classList.add("hidden");
  $("#erp-login-form").onsubmit = doErpLogin;
  $("#erp-open-assess").onclick = openErpAssess;
  $("#erp-back").onclick = () => {
    $("#erp-assess").classList.add("hidden");
    $("#erp-home").classList.remove("hidden");
  };
  $("#erp-refresh").onclick = fetchErpClasses;
  $("#erp-select-all").onclick = erpSelectAll;
  $("#erp-create-btn").onclick = createErpAssessments;
  $$("#erp-weightage .wt-inputs input").forEach((inp) => (inp.oninput = updateWtTotal));
  refreshErpUI();
}

async function refreshErpAuth() {
  const r = await call("erp_is_authed");
  state.erpAuthed = !!(r && r.authed);
  refreshErpUI();
}
function refreshErpUI() {
  $("#erp-nav-dot").classList.toggle("on", state.erpAuthed);
  $("#erp-locked").classList.toggle("hidden", state.erpAuthed);
  $("#erp-home").classList.toggle("hidden", !state.erpAuthed);
  if (!state.erpAuthed) $("#erp-assess").classList.add("hidden");
}

function openErpLogin() {
  $("#erp-login-error").textContent = "";
  $("#erp-login-modal").classList.remove("hidden");
  call("erp_get_saved").then((s) => {
    if (s && s.ok) {
      $("#erp-login-id").value = s.username || "";
      $("#erp-login-pw").value = s.password || "";
    }
  });
}

async function doErpLogin(e) {
  if (e) e.preventDefault();
  const id = $("#erp-login-id").value.trim();
  const pw = $("#erp-login-pw").value;
  const remember = $("#erp-remember").checked;
  if (!id || !pw) {
    $("#erp-login-error").textContent = "Enter your ERP Login ID and password.";
    return;
  }
  $("#erp-login-error").textContent = "";
  showLoader("Signing in to ERP…",
    "A separate ERP browser window will open — first launch can take ~15 seconds.");
  const donePromise = awaitDone("erp_login", 180000);
  const start = await call("erp_login", id, pw, remember);
  if (start && start.ok === false) {
    hideLoader();
    $("#erp-login-error").textContent = start.error || "Login failed.";
    return;
  }
  const res = await donePromise;
  hideLoader();
  if (res.ok) {
    state.erpAuthed = true;
    $("#erp-login-modal").classList.add("hidden");
    showToast("success", "ERP login successful.");
    refreshErpUI();
  } else {
    $("#erp-login-error").textContent = res.error || "Login failed.";
    showToast("error", res.error || "ERP login failed.");
  }
}

function openErpAssess() {
  $("#erp-home").classList.add("hidden");
  $("#erp-assess").classList.remove("hidden");
  if (!state.erpClasses.length) fetchErpClasses();
}

async function fetchErpClasses() {
  $("#erp-classes-status").textContent = "Loading classes…";
  showLoader("Fetching your ERP classes…",
    "Opening the assessments page and reading your class cards.");
  const donePromise = awaitDone("erp_classes", 120000);
  const start = await call("erp_fetch_classes");
  if (start && start.ok === false) {
    hideLoader();
    showToast("error", start.error || "Could not fetch classes.");
    $("#erp-classes-status").textContent = start.error || "Failed to load.";
    return;
  }
  const res = await donePromise;
  hideLoader();
  if (res.ok) {
    state.erpClasses = res.classes || [];
    state.erpSelected = new Set();
    renderErpClasses();
  } else {
    showToast("error", res.error || "Could not fetch classes.");
    $("#erp-classes-status").textContent = res.error || "Failed to load.";
  }
}

function renderErpClasses() {
  const grid = $("#erp-classes");
  grid.innerHTML = "";
  const list = state.erpClasses;
  $("#erp-classes-status").textContent = list.length
    ? `${list.length} class(es) found — select the ones to configure.`
    : "No classes found for the active term.";
  list.forEach((c, i) => {
    const el = document.createElement("div");
    el.className = "erp-class";
    el.dataset.idx = i;
    el.innerHTML =
      `<span class="erp-check"></span><h4></h4><div class="erp-sub"></div>` +
      `<div class="erp-meta">` +
      (c.classType ? `<span><b>Type:</b> ${escapeHtml(c.classType)}</span>` : "") +
      (c.department ? `<span><b>Dept:</b> ${escapeHtml(c.department)}</span>` : "") +
      (c.career ? `<span><b>Career:</b> ${escapeHtml(c.career)}</span>` : "") +
      `</div>`;
    el.querySelector("h4").textContent = c.name;
    el.querySelector(".erp-sub").textContent = c.subheading || "";
    el.onclick = () => {
      el.classList.toggle("on");
      const id = String(i);
      if (el.classList.contains("on")) state.erpSelected.add(id);
      else state.erpSelected.delete(id);
      updateErpSelection();
    };
    grid.appendChild(el);
  });
  updateErpSelection();
}

function erpSelectAll() {
  const cards = $$("#erp-classes .erp-class");
  const anyOff = cards.some((c) => !c.classList.contains("on"));
  cards.forEach((c) => {
    c.classList.toggle("on", anyOff);
    if (anyOff) state.erpSelected.add(c.dataset.idx);
    else state.erpSelected.delete(c.dataset.idx);
  });
  $("#erp-select-all").textContent = anyOff ? "Deselect all" : "Select all";
  updateErpSelection();
}

function updateErpSelection() {
  const n = state.erpSelected.size;
  $("#erp-sel-count").textContent = n;
  $("#erp-weightage").classList.toggle("hidden", n === 0);
  updateWtTotal();
}

function readWeightages() {
  const w = {};
  WT_KEYS.forEach((k) => (w[k] = parseFloat($("#wt-" + k).value) || 0));
  return w;
}
function updateWtTotal() {
  const w = readWeightages();
  const total = WT_KEYS.reduce((s, k) => s + (w[k] || 0), 0);
  const rounded = Math.round(total * 100) / 100;
  $("#wt-total").textContent = rounded;
  const is100 = Math.abs(rounded - 100) < 0.001;
  $("#wt-total-box").classList.toggle("ok", is100);
  $("#erp-create-btn").disabled = !(is100 && state.erpSelected.size > 0);
}

async function createErpAssessments() {
  const w = readWeightages();
  const total = WT_KEYS.reduce((s, k) => s + (w[k] || 0), 0);
  if (Math.abs(total - 100) > 0.001) {
    showToast("warn", `Total weightage is ${Math.round(total * 100) / 100}% — it must equal 100%.`);
    return;
  }
  if (state.erpSelected.size === 0) {
    showToast("warn", "Select at least one class.");
    return;
  }
  const quizCount = Math.max(1, parseInt($("#wt-quiz-count").value) || 1);
  const assignmentCount = Math.max(1, parseInt($("#wt-assignment-count").value) || 1);
  const studentVisible = $("#erp-visible").checked;
  const classes = [...state.erpSelected].map((idx) => {
    const c = state.erpClasses[+idx];
    return {
      id: c.id, name: c.name, configureUrl: c.configureUrl, viewUrl: c.viewUrl,
      weightages: w, quizCount, assignmentCount, studentVisible,
    };
  });

  const ok = await confirmModal("Create assessments?",
    `This will set weightages and create assessments on the ERP for ${classes.length} class(es). The ERP window will be controlled automatically — don't close it.`,
    "Create");
  if (!ok) return;

  showLoader("Creating assessments on ERP…",
    "Watch the Activity Log for live progress. Keep the ERP window open.");
  toggleConsole(true);
  const donePromise = awaitDone("erp_create", 3600000);
  const start = await call("erp_create_assessments", { classes });
  if (start && start.ok === false) {
    hideLoader();
    showToast("error", start.error || "Could not start.");
    return;
  }
  const res = await donePromise;
  hideLoader();
  if (res.ok) {
    showToast("success", `Assessments created for ${res.done} class(es).`, 6000);
  } else {
    showToast("warn", `Finished: ${res.done} ok, ${res.failed} with issues. Check the log.`, 7000);
  }
}

/* ----------------------------------------------------------------------- *
 *  Login screen extras
 * ----------------------------------------------------------------------- */
function bindLogin() {
  $("#login-form").onsubmit = doLogin;
  $("#toggle-pw").onclick = () => {
    const inp = $("#password");
    inp.type = inp.type === "password" ? "text" : "password";
  };
  $("#skip-login").onclick = () => {
    state.authed = false;
    state.username = null;
    enterApp();
    switchView("checker");
    showToast("info", "Folder tools ready. Sign in later to enable scraping.");
  };
}

/* ----------------------------------------------------------------------- *
 *  Init
 * ----------------------------------------------------------------------- */
function init() {
  bindLogin();
  bindConsole();
  bindScraper();
  bindChecker();
  bindRename();
  bindErp();
  $$(".nav-item").forEach((b) => (b.onclick = () => switchView(b.dataset.view)));
  $("#logout-btn").onclick = doLogout;
  updateConsoleBadge();

  // start polling the backend for streamed events
  setInterval(drainLoop, 300);

  // prefill saved credentials
  call("get_saved").then((saved) => {
    if (saved && saved.ok) {
      $("#username").value = saved.username || "";
      $("#password").value = saved.password || "";
    }
  });
}
document.addEventListener("DOMContentLoaded", init);
