(() => {
  "use strict";

  const THEME_KEY = "muse_studio_theme";
  const HIDE_CREDS_KEY = "muse_studio_hide_creds";
  const MAIL_MODE_KEY = "muse_tool_mail_mode";
  const MAX_JOBS = 20;
  const SUB_STAGE_KEYS = new Set(["sub_get_ref", "sub_redeem_ref", "sub_change_pw"]);
  const RUNNABLE_STATUS_FILTERS = new Set([
    "pending",
    "fail",
    "created",
    "sub_get_ref",
    "sub_redeem_ref",
    "sub_change_pw",
    "done",
    "over_48h",
    "verify",
    "dead",
  ]);

  const state = {
    data: null,
    activeTab: "accounts",
    accountFilters: new Set(),
    accountQuery: "",
    selectedEmails: new Set(),
    trackedBatchEmails: new Set(),
    drawerEmail: null,
    pollTimer: null,
    pollFailures: 0,
    lastRunError: "",
    hideCreds: false,
    confirmDeleteInst: null,
    confirmDeleteTimer: null,
    deletingInsts: new Set(),
    otpModalEmails: [],
    otpActiveEmail: "",
  };

  const els = {
    enginePill: document.getElementById("engine-pill"),
    engineStatusText: document.getElementById("engine-status-text"),
    privacyToggle: document.getElementById("privacy-toggle"),
    privacyToggleLabel: document.getElementById("privacy-toggle-label"),
    themeToggle: document.getElementById("theme-toggle"),
    openOtpBtn: document.getElementById("open-otp-btn"),
    openExportBtn: document.getElementById("open-export-btn"),
    reloadBtn: document.getElementById("reload-btn"),

    kpiTotal: document.getElementById("kpi-total"),
    kpiPendingSub: document.getElementById("kpi-pending-sub"),
    kpiRunning: document.getElementById("kpi-running"),
    kpiWorkersSub: document.getElementById("kpi-workers-sub"),
    kpiCreated: document.getElementById("kpi-created"),
    kpiDone: document.getElementById("kpi-done"),
    kpiRefSub: document.getElementById("kpi-ref-sub"),
    kpiFail: document.getElementById("kpi-fail"),
    kpiFailSub: document.getElementById("kpi-fail-sub"),

    cfgJobs: document.getElementById("cfg-jobs"),
    jobsDec: document.getElementById("jobs-dec"),
    jobsInc: document.getElementById("jobs-inc"),
    cfgPassword: document.getElementById("cfg-password"),
    togglePwVis: document.getElementById("toggle-pw-vis"),
    cfgRetries: document.getElementById("cfg-retries"),
    cfgMode: document.getElementById("cfg-mode"),
    cfgMailMode: document.getElementById("cfg-mail-mode"),
    mailModeHotmailSlot: document.getElementById("mail-mode-hotmail-slot"),
    mailModeTempmailSlot: document.getElementById("mail-mode-tempmail-slot"),
    openImportMailBtn: document.getElementById("open-import-mail-btn"),
    cfgTempmailCount: document.getElementById("cfg-tempmail-count"),
    cfgArrangeWindows: document.getElementById("cfg-arrange-windows"),
    cfgDeleteVm: document.getElementById("cfg-delete-vm"),
    cfgSkipCreated: document.getElementById("cfg-skip-created"),
    cfgSkipDone: document.getElementById("cfg-skip-done"),
    startRunBtn: document.getElementById("start-run-btn"),
    runSelectedBtn: document.getElementById("run-selected-btn"),
    loadErrorBanner: document.getElementById("load-error-banner"),

    mainTabs: document.getElementById("main-tabs"),
    tabBadgeAccounts: document.getElementById("tab-badge-accounts"),
    tabBadgeRefs: document.getElementById("tab-badge-refs"),
    tabBadgeLogs: document.getElementById("tab-badge-logs"),
    tabBadgeInstances: document.getElementById("tab-badge-instances"),

    panelAccounts: document.getElementById("panel-accounts"),
    panelRefs: document.getElementById("panel-refs"),
    panelLogs: document.getElementById("panel-logs"),
    panelInstances: document.getElementById("panel-instances"),

    accountSearch: document.getElementById("account-search"),
    accountFilters: document.getElementById("account-filters"),
    batchFilterPill: document.getElementById("batch-filter-pill"),
    runFilteredStatusesBtn: document.getElementById("run-filtered-statuses-btn"),
    selectionBar: document.getElementById("selection-bar"),
    selectionCountLabel: document.getElementById("selection-count-label"),
    openSelectedAccountsBtn: document.getElementById("open-selected-accounts-btn"),
    checkVideoSelectedBtn: document.getElementById("check-video-selected-btn"),
    readOtpSelectedBtn: document.getElementById("read-otp-selected-btn"),
    copySelectedEmailBtn: document.getElementById("copy-selected-email-btn"),
    copySelectedFullBtn: document.getElementById("copy-selected-full-btn"),
    bulkStatusSelect: document.getElementById("bulk-status-select"),
    applyBulkStatusBtn: document.getElementById("apply-bulk-status-btn"),
    bulkNoteInput: document.getElementById("bulk-note-input"),
    applyBulkNoteBtn: document.getElementById("apply-bulk-note-btn"),
    clearSelectionBarBtn: document.getElementById("clear-selection-bar-btn"),
    selectAllAccounts: document.getElementById("select-all-accounts"),
    accountRows: document.getElementById("account-rows"),

    refAddForm: document.getElementById("ref-add-form"),
    refEmailInput: document.getElementById("ref-email-input"),
    refCodeInput: document.getElementById("ref-code-input"),
    refGrid: document.getElementById("ref-grid"),

    logCountLabel: document.getElementById("log-count-label"),
    logConsole: document.getElementById("log-console"),
    copyAllDoneBtn: document.getElementById("copy-all-done-btn"),
    resultList: document.getElementById("result-list"),
    instanceGrid: document.getElementById("instance-grid"),

    drawerBackdrop: document.getElementById("drawer-backdrop"),
    detailDrawer: document.getElementById("detail-drawer"),
    drawerStatusChip: document.getElementById("drawer-status-chip"),
    drawerEmail: document.getElementById("drawer-email"),
    drawerCloseBtn: document.getElementById("drawer-close-btn"),
    drawerBody: document.getElementById("drawer-body"),
    toastRoot: document.getElementById("toast-root"),

    importMailModal: document.getElementById("import-mail-modal"),
    importMailClose: document.getElementById("import-mail-close"),
    importMailCancel: document.getElementById("import-mail-cancel"),
    importMailTextarea: document.getElementById("import-mail-textarea"),
    importMailPreview: document.getElementById("import-mail-preview"),
    importMailError: document.getElementById("import-mail-error"),
    importMailSubmit: document.getElementById("import-mail-submit"),

    exportFileModal: document.getElementById("export-file-modal"),
    exportFileClose: document.getElementById("export-file-close"),
    exportFileCancel: document.getElementById("export-file-cancel"),
    exportFileSummary: document.getElementById("export-file-summary"),
    exportFilteredOnly: document.getElementById("export-filtered-only"),
    exportIncludeOauth: document.getElementById("export-include-oauth"),
    exportFileError: document.getElementById("export-file-error"),
    exportCsvBtn: document.getElementById("export-csv-btn"),
    exportTxtBtn: document.getElementById("export-txt-btn"),

    otpModal: document.getElementById("otp-modal"),
    otpModalClose: document.getElementById("otp-modal-close"),
    otpModalCancel: document.getElementById("otp-modal-cancel"),
    otpSelectedChips: document.getElementById("otp-selected-chips"),
    otpPicker: document.getElementById("otp-picker"),
    otpAccountSearch: document.getElementById("otp-account-search"),
    otpAccountSuggestions: document.getElementById("otp-account-suggestions"),
    otpDetectPreview: document.getElementById("otp-detect-preview"),
    otpInput: document.getElementById("otp-input"),
    otpSenderFilter: document.getElementById("otp-sender-filter"),
    otpReadBtn: document.getElementById("otp-read-btn"),
    otpError: document.getElementById("otp-error"),
    otpResultBox: document.getElementById("otp-result-box"),
  };

  function showToast(msg) {
    const t = document.createElement("div");
    t.className = "toast";
    t.textContent = msg;
    els.toastRoot.appendChild(t);
    setTimeout(() => t.remove(), 2400);
  }

  async function copyText(text, label) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    showToast(label);
  }

  async function api(url, options = {}) {
    let res;
    try {
      res = await fetch(url, {
        ...options,
        headers: {
          Accept: "application/json",
          ...(options.body ? { "Content-Type": "application/json" } : {}),
          ...(options.headers || {}),
        },
      });
    } catch {
      throw new Error("Không kết nối được máy chủ Muse Tool. Hãy kiểm tra ứng dụng còn đang chạy.");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Lỗi máy chủ (${res.status})`);
    }
    return data;
  }

  function isVideoAgeVerify(errMsg = "", userNote = "") {
    return /xác minh tuổi bằng video/i.test(`${errMsg || ""} ${userNote || ""}`);
  }

  function getSubStage(acc) {
    if (!acc) return "";
    if (acc.sub_stage) return acc.sub_stage;
    if (acc.status === "created") {
      if (!(acc.own_ref || "").trim()) return "sub_get_ref";
      if (!(acc.redeemed_code || "").trim()) return "sub_redeem_ref";
      return "sub_change_pw";
    }
    if (acc.status === "fail" && isDeferredPassword(acc.error_message)) {
      return "sub_change_pw";
    }
    return "";
  }

  function statusLabel(status, errMsg = "", userNote = "", acc = null) {
    if (status === "running") return "Đang chạy";
    if (status === "created") {
      const sub = getSubStage(acc);
      if (sub === "sub_get_ref") return "Bước phụ • Lấy ref";
      if (sub === "sub_redeem_ref") return "Bước phụ • Nhập ref";
      if (sub === "sub_change_pw") return "Bước phụ • Đổi MK";
      return "Đã tạo thành công";
    }
    if (status === "done") return "Hoàn thành";
    if (status === "verify") {
      return isVideoAgeVerify(errMsg, userNote) ? "Lỗi nặng (Xác minh video)" : "Chờ xác minh";
    }
    if (status === "dead") return "Acc chết";
    if (status === "fail") {
      return isDeferredPassword(errMsg) ? "Chưa đổi MK" : "Lỗi chưa tạo";
    }
    return "Chờ chạy";
  }

  function isDeferredPassword(errMsg) {
    return /chưa đổi mk|try again later/i.test(errMsg || "");
  }

  function displayEmail(email) {
    if (!email) return "";
    return state.hideCreds ? "••••••••@••••••" : email;
  }

  function displayPassword(pw) {
    if (!pw) return "";
    return state.hideCreds ? "••••••••" : pw;
  }

  function displayRedeemed(code) {
    if (!code) return "";
    return code === "ALREADY_REDEEMED" ? "Đã nhập" : code;
  }

  function maskEmailsInText(text) {
    const raw = text || "";
    if (!state.hideCreds) return raw;
    return raw
      .replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, "••••••••@••••••")
      .replace(/(pass=|MK:\s*)([^\s|]+)/gi, "$1••••••••");
  }

  function makePill(text, cls = "", onClick = null) {
    const el = document.createElement(onClick ? "button" : "span");
    if (onClick) el.type = "button";
    el.className = `info-pill ${cls}`.trim();
    el.textContent = text;
    if (onClick) {
      el.classList.add("is-copyable");
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        onClick();
      });
    }
    return el;
  }

  function formatShortDateTime(ts) {
    const txt = String(ts || "").trim();
    if (!txt) return "";
    const m = txt.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}:\d{2})(?::\d{2})?/);
    if (m) return `${m[3]}/${m[2]} ${m[4]}`;
    return txt;
  }

  function formatAgeLabel(ageHours) {
    if (ageHours === null || ageHours === undefined || Number.isNaN(Number(ageHours))) return "";
    const h = Number(ageHours);
    return h >= 10 ? `${Math.round(h)}h` : `${h.toFixed(1)}h`;
  }

  function syncMailModeUI() {
    const mode = els.cfgMailMode ? els.cfgMailMode.value : "hotmail";
    const isTempmail = mode === "tempmail";
    if (els.mailModeHotmailSlot) els.mailModeHotmailSlot.hidden = isTempmail;
    if (els.mailModeTempmailSlot) els.mailModeTempmailSlot.hidden = !isTempmail;
  }

  /* ---------- Renderers ---------- */
  function renderTopAndKpi() {
    const d = state.data;
    if (!d) return;
    const c = d.counts || {};
    const mc = d.mail_counts || {};
    const hotmailCount = Number(mc.hotmail !== undefined ? mc.hotmail : (c.total || 0));
    els.kpiTotal.textContent = String(c.total || 0);
    els.kpiPendingSub.textContent = `${c.pending || 0} chờ`;
    els.kpiRunning.textContent = String(c.running || 0);
    els.kpiWorkersSub.textContent = d.running
      ? `${d.active_jobs || 0} luồng`
      : "0 luồng";
    if (els.kpiCreated) els.kpiCreated.textContent = String(c.created || 0);
    els.kpiDone.textContent = String(c.done || 0);

    const eligibleRefs = (d.refs || []).filter((r) => (r.eligible !== undefined ? r.eligible : r.remaining > 0)).length;
    const doneOver48 = c.done_over_48h || 0;
    els.kpiRefSub.textContent = doneOver48 > 0
      ? `${eligibleRefs} mã còn lượt • ${doneOver48} DONE >48h`
      : `${eligibleRefs} mã còn lượt`;
    els.kpiFail.textContent = String(c.fail || 0);
    if (els.kpiFailSub) {
      const verifyCount = c.verify || 0;
      const deadCount = c.dead || 0;
      els.kpiFailSub.textContent = (verifyCount + deadCount) > 0
        ? `${verifyCount} xác minh • ${deadCount} chết`
        : "Bấm dòng để xem";
    }

    if (els.openImportMailBtn) {
      const importSpan = els.openImportMailBtn.querySelector("span");
      if (importSpan) importSpan.textContent = `Nhập mail (${hotmailCount})`;
    }
    syncMailModeUI();

    els.enginePill.classList.toggle("is-running", Boolean(d.running));
    if (d.running) {
      els.engineStatusText.textContent = d.stopping
        ? "Đang dừng..."
        : `Đang chạy (${d.active_jobs})`;
    } else {
      els.engineStatusText.textContent = "Sẵn sàng";
    }

    const selCount = state.selectedEmails.size;
    const selectedAccs = selCount > 0 ? (d.accounts || []).filter((a) => state.selectedEmails.has(a.address)) : [];
    const failSelected = selectedAccs.filter((a) => a.status === "fail").length;
    const createdSelected = selectedAccs.filter((a) => a.status === "created").length;
    const allFailed = selectedAccs.length > 0 && failSelected === selectedAccs.length;
    const allCreated = selectedAccs.length > 0 && createdSelected === selectedAccs.length;
    const mailMode = els.cfgMailMode ? els.cfgMailMode.value : "hotmail";
    const tmCount = els.cfgTempmailCount ? Math.max(1, Math.min(500, Number(els.cfgTempmailCount.value) || 5)) : 5;

    els.startRunBtn.classList.toggle("is-stopping", Boolean(d.running));
    const subC = d.sub_counts || {};
    if (els.accountFilters) {
      const countMap = {
        all: c.total || 0,
        pending: c.pending || 0,
        fail: c.fail || 0,
        created: c.created || 0,
        sub_get_ref: subC.sub_get_ref || 0,
        sub_redeem_ref: subC.sub_redeem_ref || 0,
        sub_change_pw: subC.sub_change_pw || 0,
        running: c.running || 0,
        done: c.done || 0,
        over_48h: c.over_48h || 0,
        verify: c.verify || 0,
        dead: c.dead || 0,
      };
      els.accountFilters.querySelectorAll(".filter-count[data-count-for]").forEach((el) => {
        const key = el.dataset.countFor;
        if (key && Object.prototype.hasOwnProperty.call(countMap, key)) {
          el.textContent = String(countMap[key]);
        }
      });
    }

    const filteredRunnableCount = state.accountFilters.size > 0
      ? filteredAccountsList().filter((a) => a.status !== "running").length
      : 0;
    if (els.runFilteredStatusesBtn) {
      const showFilteredRun = !d.running && state.accountFilters.size > 0 && filteredRunnableCount > 0;
      els.runFilteredStatusesBtn.hidden = !showFilteredRun;
      if (showFilteredRun) {
        els.runFilteredStatusesBtn.textContent = `Chạy tình trạng đã chọn (${filteredRunnableCount})`;
      }
    }

    const span = els.startRunBtn.querySelector("span");
    if (span) {
      if (d.running) {
        span.textContent = "Dừng chạy";
      } else if (selCount > 0) {
        const labelPrefix = allCreated
          ? "Chạy bước phụ đã chọn"
          : allFailed
            ? "Chạy lại đã chọn"
            : (failSelected > 0 || createdSelected > 0)
              ? "Chạy / Tiếp tục đã chọn"
              : "Chạy đã chọn";
        span.textContent = `${labelPrefix} (${selCount})`;
      } else if (state.accountFilters.size > 0 && filteredRunnableCount > 0) {
        span.textContent = `Chạy đã lọc (${filteredRunnableCount})`;
      } else if (mailMode === "tempmail") {
        span.textContent = `Chạy TempMail (${tmCount})`;
      } else {
        span.textContent = "Bắt đầu chạy";
      }
    }

    const bannerMsg = d.load_error || d.run_error || "";
    els.loadErrorBanner.hidden = !bannerMsg;
    if (bannerMsg) els.loadErrorBanner.textContent = bannerMsg;
    if (d.run_error && d.run_error !== state.lastRunError) {
      state.lastRunError = d.run_error;
      showToast(d.run_error);
    } else if (!d.run_error) {
      state.lastRunError = "";
    }

    els.tabBadgeAccounts.textContent = String((d.accounts || []).length);
    els.tabBadgeRefs.textContent = String((d.refs || []).length);
    els.tabBadgeLogs.textContent = String((d.logs || []).length);
    els.tabBadgeInstances.textContent = String((d.instances || []).length);

    els.runSelectedBtn.hidden = selCount === 0 || Boolean(d.running);
    els.runSelectedBtn.classList.remove("btn-retry-failed");
    els.runSelectedBtn.querySelector("span").textContent = `Bỏ chọn (${selCount})`;

    if (els.selectionBar) {
      els.selectionBar.hidden = selCount === 0;
    }
    if (els.selectionCountLabel) {
      els.selectionCountLabel.textContent = `Đã chọn ${selCount} tài khoản`;
    }
    if (els.openSelectedAccountsBtn) {
      els.openSelectedAccountsBtn.disabled = Boolean(d.running) || selCount === 0;
      els.openSelectedAccountsBtn.textContent = selCount > 1 ? `Mở nick (${selCount})` : "Mở nick đã chọn";
    }
    if (els.checkVideoSelectedBtn) {
      const eligibleVideoSelected = selectedAccs.filter((a) => a.status === "created" || a.status === "done").length;
      els.checkVideoSelectedBtn.disabled = Boolean(d.running) || eligibleVideoSelected === 0;
      els.checkVideoSelectedBtn.textContent = eligibleVideoSelected > 0
        ? `Check tạo video (${eligibleVideoSelected})`
        : "Check tạo video";
      els.checkVideoSelectedBtn.title = eligibleVideoSelected > 0
        ? `Tự login & hỏi Muse xem ${eligibleVideoSelected} nick đã tạo có tạo được video không`
        : "Chỉ dùng được cho các nick Đã tạo hoặc Hoàn thành";
    }
    if (els.readOtpSelectedBtn) {
      els.readOtpSelectedBtn.disabled = selCount === 0;
      els.readOtpSelectedBtn.textContent = selCount > 1 ? `Đọc OTP (${selCount})` : "Đọc OTP";
    }
  }

  function syncSelectAllCheckbox(visibleList) {
    if (!els.selectAllAccounts) return;
    const list = Array.isArray(visibleList) ? visibleList : [];
    const selectedVisible = list.filter((a) => state.selectedEmails.has(a.address)).length;
    els.selectAllAccounts.checked = list.length > 0 && selectedVisible === list.length;
    els.selectAllAccounts.indeterminate = selectedVisible > 0 && selectedVisible < list.length;
  }

  function updateBatchFilterPill() {
    if (
      state.trackedBatchEmails.size === 0 &&
      state.data &&
      Array.isArray(state.data.tracked_batch_emails) &&
      state.data.tracked_batch_emails.length > 0
    ) {
      state.trackedBatchEmails = new Set(
        state.data.tracked_batch_emails.map((e) => String(e).toLowerCase())
      );
    }
    if (!els.batchFilterPill) return;
    if (state.trackedBatchEmails.size === 0) {
      els.batchFilterPill.hidden = true;
      if (state.accountFilters.has("batch")) {
        state.accountFilters.delete("batch");
        syncFilterPillsUI();
      }
      return;
    }
    els.batchFilterPill.hidden = false;
    const tracked = ((state.data && state.data.accounts) || []).filter((a) =>
      state.trackedBatchEmails.has(a.address.toLowerCase())
    );
    const total = tracked.length || state.trackedBatchEmails.size;
    const okCount = tracked.filter((a) => a.status === "done" || a.status === "created").length;
    const prefix = state.data && state.data.running ? "Đợt đang chạy" : "Đợt vừa chạy";
    els.batchFilterPill.textContent = `${prefix} (${okCount}/${total} OK)`;
  }

  function syncFilterPillsUI() {
    if (!els.accountFilters) return;
    const noneSelected = state.accountFilters.size === 0;
    els.accountFilters.querySelectorAll(".filter-pill").forEach((p) => {
      const k = p.dataset.filter;
      const active = k === "all" ? noneSelected : state.accountFilters.has(k);
      p.classList.toggle("is-active", active);
      p.setAttribute("aria-pressed", String(active));
    });
  }

  function setAccountFilter(filterKey, { clearSelection = true, render = true } = {}) {
    state.accountFilters.clear();
    if (filterKey && filterKey !== "all") {
      state.accountFilters.add(filterKey);
    }
    if (clearSelection) state.selectedEmails.clear();
    syncFilterPillsUI();
    if (render) {
      renderTopAndKpi();
      renderAccounts();
    }
  }

  function toggleAccountFilter(filterKey, { clearSelection = true, render = true } = {}) {
    const key = filterKey || "all";
    if (key === "all") {
      state.accountFilters.clear();
    } else if (state.accountFilters.has(key)) {
      state.accountFilters.delete(key);
    } else {
      state.accountFilters.add(key);
      if (key === "created") {
        SUB_STAGE_KEYS.forEach((sk) => state.accountFilters.delete(sk));
      } else if (SUB_STAGE_KEYS.has(key)) {
        state.accountFilters.delete("created");
      }
    }
    if (clearSelection) state.selectedEmails.clear();
    syncFilterPillsUI();
    if (render) {
      renderTopAndKpi();
      renderAccounts();
    }
  }

  function accountMatchesFilter(acc, key) {
    if (key === "batch") {
      return state.trackedBatchEmails.has(acc.address.toLowerCase());
    }
    if (key === "over_48h") {
      return Boolean(acc.over_48h);
    }
    if (SUB_STAGE_KEYS.has(key)) {
      return getSubStage(acc) === key;
    }
    return acc.status === key;
  }

  function filteredAccountsList() {
    const all = (state.data && state.data.accounts) || [];
    const q = state.accountQuery.trim().toLowerCase();
    return all.filter((acc) => {
      if (state.accountFilters.size > 0) {
        let matched = false;
        for (const key of state.accountFilters) {
          if (accountMatchesFilter(acc, key)) {
            matched = true;
            break;
          }
        }
        if (!matched) return false;
      }
      if (!q) return true;
      return (
        acc.address.toLowerCase().includes(q) ||
        (acc.own_ref || "").toLowerCase().includes(q) ||
        (acc.redeemed_code || "").toLowerCase().includes(q) ||
        (acc.step_label || "").toLowerCase().includes(q) ||
        (acc.instance || "").toLowerCase().includes(q) ||
        (acc.user_note || "").toLowerCase().includes(q) ||
        (acc.created_tz || "").toLowerCase().includes(q) ||
        (acc.display_time || "").toLowerCase().includes(q) ||
        (acc.over_48h && q.includes("48h"))
      );
    });
  }

  function renderAccounts() {
    const list = filteredAccountsList();
    syncSelectAllCheckbox(list);
    if (!list.length) {
      const box = document.createElement("div");
      box.className = "empty-box";
      box.textContent = "Không có tài khoản nào khớp bộ lọc.";
      els.accountRows.replaceChildren(box);
      return;
    }

    const frag = document.createDocumentFragment();
    list.forEach((acc) => {
      const isRedFlagged =
        acc.note_color === "red" ||
        /không\s*t[aạ]o\s*đ[uư][oợ]c\s*video/i.test(acc.user_note || "");
      const row = document.createElement("div");
      const rowClasses = ["account-row"];
      if (acc.status === "dead") rowClasses.push("is-dead");
      if (isRedFlagged) rowClasses.push("is-red-flagged");
      row.className = rowClasses.join(" ");
      row.addEventListener("click", () => openDrawer(acc.address));

      // 1. Checkbox
      const checkCol = document.createElement("label");
      checkCol.className = "col-check";
      checkCol.addEventListener("click", (e) => e.stopPropagation());
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.selectedEmails.has(acc.address);
      cb.addEventListener("change", () => {
        if (cb.checked) state.selectedEmails.add(acc.address);
        else state.selectedEmails.delete(acc.address);
        syncSelectAllCheckbox(filteredAccountsList());
        renderTopAndKpi();
      });
      checkCol.appendChild(cb);

      // 2. Account & Status
      const accCol = document.createElement("div");
      accCol.className = "acc-primary";
      const lineBadge = document.createElement("span");
      lineBadge.className = "acc-line";
      lineBadge.textContent = `#${acc.line}`;

      const emailWrap = document.createElement("div");
      emailWrap.className = "acc-email-wrap";
      const emailLine = document.createElement("div");
      emailLine.className = "acc-email-line";
      const emailSpan = document.createElement("span");
      emailSpan.className = "acc-email";
      emailSpan.textContent = displayEmail(acc.address);
      emailLine.appendChild(emailSpan);
      if (acc.provider === "mailtm") {
        const provTag = document.createElement("span");
        provTag.className = "provider-badge is-mailtm";
        provTag.textContent = "mail.tm";
        emailLine.appendChild(provTag);
      }

      const sub = document.createElement("div");
      sub.className = "acc-sub";
      const deferredPw = acc.status === "fail" && isDeferredPassword(acc.error_message);
      const chip = document.createElement("span");
      chip.className = deferredPw ? "status-chip is-warn" : `status-chip is-${acc.status}`;
      chip.textContent = statusLabel(acc.status, acc.error_message, acc.user_note, acc);
      sub.appendChild(chip);
      if (acc.instance) {
        const inst = document.createElement("span");
        inst.className = "mono";
        inst.textContent = acc.instance;
        sub.appendChild(inst);
      }
      if (acc.display_time) {
        const tm = document.createElement("span");
        tm.className = "acc-time-chip";
        const shortTm = formatShortDateTime(acc.display_time);
        const ageTxt = formatAgeLabel(acc.age_hours);
        tm.textContent = ageTxt ? `${shortTm} (${ageTxt})` : shortTm;
        const tipParts = [];
        if (acc.created_at) tipParts.push(`Tạo: ${acc.created_at}`);
        if (acc.completed_at) tipParts.push(`Xong: ${acc.completed_at}`);
        if (!tipParts.length) tipParts.push(`Cập nhật: ${acc.display_time}`);
        tm.title = tipParts.join(" • ");
        sub.appendChild(tm);
      }
      if (acc.over_48h) {
        const o48 = document.createElement("span");
        const warnExpired = acc.status !== "done";
        o48.className = warnExpired ? "badge-over48 is-expired-warn" : "badge-over48";
        o48.textContent = "Quá 48h";
        o48.title = warnExpired
          ? "Nick đã tạo quá 48h — có thể đã hết hạn nhập mã ref trong Settings (Muse giới hạn 48h từ lúc tạo nick)."
          : "Hoàn thành quá 48h (mã mời của nick vẫn còn dùng được; chỉ nick mới nhập ref mới giới hạn 48h).";
        sub.appendChild(o48);
      }
      if (acc.status === "running") {
        const liveStep = document.createElement("span");
        liveStep.className = "acc-live-step";
        liveStep.textContent = `${acc.step_index || 0}/${acc.step_total || 13} • ${acc.step_label || "Đang chạy"}`;
        liveStep.title = liveStep.textContent;
        sub.appendChild(liveStep);
      }

      emailWrap.appendChild(emailLine);
      emailWrap.appendChild(sub);
      accCol.appendChild(lineBadge);
      accCol.appendChild(emailWrap);

      // 3. Note Column (replaced 13-step progress bar)
      const noteCol = document.createElement("div");
      noteCol.className = "col-note-cell";
      const noteText = document.createElement("span");
      const noteVal = (acc.user_note || "").trim();
      const noteClasses = ["account-note-text"];
      if (!noteVal) noteClasses.push("is-empty");
      if (isRedFlagged) noteClasses.push("is-red");
      else if (/^t[aạ]o\s*đ[uư][oợ]c\s*video/i.test(noteVal)) noteClasses.push("is-ok");
      else if (/^ch[uư]a\s*(?:check|r[oõ])/i.test(noteVal)) noteClasses.push("is-warn");
      noteText.className = noteClasses.join(" ");
      noteText.textContent = noteVal || "—";
      if (noteVal) noteText.title = noteVal;
      noteCol.appendChild(noteText);

      // 4. Registration Info Pills
      const infoCol = document.createElement("div");
      infoCol.className = "info-badges";
      if (acc.password) {
        infoCol.appendChild(
          makePill(`MK: ${displayPassword(acc.password)}`, "mono", () => copyText(acc.password, "Đã sao chép mật khẩu"))
        );
      }
      if (acc.own_ref) {
        infoCol.appendChild(makePill(`Ref: ${acc.own_ref}`, "is-success mono", () => copyText(acc.own_ref, `Đã sao chép mã ${acc.own_ref}`)));
      } else if (acc.status === "created") {
        infoCol.appendChild(makePill("Chưa lấy ref", "is-warn"));
      }
      if (acc.redeemed_code) {
        const redeemedLabel = acc.redeemed_code === "ALREADY_REDEEMED"
          ? "Đã nhập ref"
          : `Đã nhập: ${acc.redeemed_code}`;
        infoCol.appendChild(makePill(redeemedLabel, "mono"));
      } else if (acc.status === "created") {
        infoCol.appendChild(makePill("Chưa nhập ref", "is-warn"));
      }
      if (acc.status === "created") {
        const mkPill = makePill("Chưa đổi MK", "is-warn");
        if (acc.error_message) mkPill.title = acc.error_message;
        infoCol.appendChild(mkPill);
      }
      if (acc.status === "verify") {
        if (isVideoAgeVerify(acc.error_message, acc.user_note)) {
          infoCol.appendChild(makePill("Lỗi nặng: Xác minh tuổi bằng video", "is-danger"));
        } else {
          infoCol.appendChild(makePill("Đang chờ xác minh", "is-verify"));
        }
      }
      if (acc.status === "dead") {
        infoCol.appendChild(makePill("Acc chết / Bị quét", "is-dead"));
      }
      if (acc.signup_otp) {
        infoCol.appendChild(makePill(`OTP ĐK: ${acc.signup_otp}`, "mono"));
      }
      if (acc.reset_otp) {
        infoCol.appendChild(makePill(`OTP MK: ${acc.reset_otp}`, "mono"));
      }
      if (acc.dob) {
        infoCol.appendChild(makePill(`DOB: ${acc.dob}`));
      }
      if (acc.created_tz) {
        infoCol.appendChild(makePill(`TZ: ${acc.created_tz}`, "is-tz mono"));
      }
      if (acc.status === "fail" && acc.error_step) {
        if (deferredPw) {
          infoCol.appendChild(makePill("Chưa đổi MK (để sau chạy lại)", "is-warn"));
        } else {
          infoCol.appendChild(makePill(`Lỗi tại ${acc.error_step}`, "is-danger"));
        }
      }
      if (!infoCol.childElementCount) {
        infoCol.appendChild(makePill("Chưa có dữ liệu chạy"));
      }

      // 5. Actions
      const actCol = document.createElement("div");
      actCol.className = "row-actions";
      const openOneBtn = document.createElement("button");
      openOneBtn.type = "button";
      openOneBtn.className = "btn-outline btn-open-acc btn-sm";
      openOneBtn.textContent = "Mở nick";
      openOneBtn.disabled = Boolean(state.data && state.data.running);
      openOneBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openAccounts([acc.address]);
      });

      const runOneBtn = document.createElement("button");
      runOneBtn.type = "button";
      runOneBtn.className = acc.status === "created"
        ? "btn-outline btn-continue-sub btn-sm"
        : acc.status === "fail"
          ? "btn-outline btn-retry-failed btn-sm"
          : "btn-outline btn-sm";
      runOneBtn.textContent = acc.status === "created"
        ? "Chạy bước phụ"
        : acc.status === "fail"
          ? "Chạy lại"
          : "Chạy";
      runOneBtn.disabled = Boolean(state.data && state.data.running);
      runOneBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        startRun([acc.address], { forceSingle: true });
      });

      const detailBtn = document.createElement("button");
      detailBtn.type = "button";
      detailBtn.className = "btn-outline btn-sm";
      detailBtn.textContent = "Chi tiết";
      detailBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openDrawer(acc.address);
      });

      actCol.appendChild(openOneBtn);
      actCol.appendChild(runOneBtn);
      actCol.appendChild(detailBtn);

      row.appendChild(checkCol);
      row.appendChild(accCol);
      row.appendChild(noteCol);
      row.appendChild(infoCol);
      row.appendChild(actCol);
      frag.appendChild(row);
    });

    els.accountRows.replaceChildren(frag);
  }

  function renderRefs() {
    const refs = (state.data && state.data.refs) || [];
    if (!refs.length) {
      const box = document.createElement("div");
      box.className = "empty-box";
      box.textContent = "Chưa có mã mời nào trong H:\\muse\\ref.txt.";
      els.refGrid.replaceChildren(box);
      return;
    }

    const frag = document.createDocumentFragment();
    refs.forEach((item) => {
      const card = document.createElement("div");
      card.className = item.video_status === "no_video" ? "ref-card is-ref-blocked" : "ref-card";

      const top = document.createElement("div");
      top.className = "ref-card-top";
      const codeBtn = document.createElement("button");
      codeBtn.type = "button";
      codeBtn.className = "ref-code-btn";
      codeBtn.textContent = item.code;
      codeBtn.title = "Bấm để copy mã mời";
      codeBtn.addEventListener("click", () => copyText(item.code, `Đã sao chép mã ${item.code}`));

      const remBadge = document.createElement("span");
      if (item.video_status === "no_video") {
        remBadge.className = "status-chip is-fail";
        remBadge.textContent = "Bỏ qua (không tạo video)";
      } else if (item.video_status === "unchecked") {
        remBadge.className = "status-chip is-warn";
        remBadge.textContent = "Chưa check video";
      } else if (item.video_status === "can_video") {
        remBadge.className = `status-chip ${item.remaining > 0 ? "is-done" : "is-fail"}`;
        remBadge.textContent = item.remaining > 0 ? `Tạo video • Còn ${item.remaining} lượt` : `Đã đầy ${item.max_uses}/${item.max_uses}`;
      } else {
        remBadge.className = `status-chip ${item.remaining > 0 ? "is-done" : "is-fail"}`;
        remBadge.textContent = item.remaining > 0 ? `Còn ${item.remaining} lượt` : `Đã đầy ${item.max_uses}/${item.max_uses}`;
      }
      top.appendChild(codeBtn);
      top.appendChild(remBadge);

      const email = document.createElement("div");
      email.className = "ref-email";
      email.textContent = displayEmail(item.email);

      let metaRow = null;
      if (item.display_time || item.over_48h) {
        metaRow = document.createElement("div");
        metaRow.className = "ref-meta";
        if (item.display_time) {
          const tm = document.createElement("span");
          tm.className = "acc-time-chip";
          const ageTxt = formatAgeLabel(item.age_hours);
          tm.textContent = ageTxt
            ? `${formatShortDateTime(item.display_time)} (${ageTxt})`
            : formatShortDateTime(item.display_time);
          const tip = [];
          if (item.created_at) tip.push(`Tạo: ${item.created_at}`);
          if (item.completed_at) tip.push(`Xong: ${item.completed_at}`);
          if (tip.length) tm.title = tip.join(" • ");
          metaRow.appendChild(tm);
        }
        if (item.over_48h) {
          const o48 = document.createElement("span");
          o48.className = "badge-over48";
          o48.textContent = "Quá 48h";
          o48.title = "Nick chủ mã tạo/xong quá 48h (mã mời vẫn nhập cho nick mới bình thường, chỉ nick mới tạo >48h mới hết hạn nhập ref).";
          metaRow.appendChild(o48);
        }
      }

      const progWrap = document.createElement("div");
      progWrap.className = "step-wrap";
      const progTop = document.createElement("div");
      progTop.className = "step-top";
      const lbl = document.createElement("span");
      lbl.className = "muted-text";
      lbl.textContent = "Số lượt đã dùng";
      const frac = document.createElement("span");
      frac.className = "step-frac";
      frac.textContent = `${item.count}/${item.max_uses}`;
      progTop.appendChild(lbl);
      progTop.appendChild(frac);

      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = `progress-fill ${item.remaining > 0 ? "is-done" : "is-fail"}`;
      fill.style.width = `${Math.min(100, Math.round((item.count / item.max_uses) * 100))}%`;
      track.appendChild(fill);
      progWrap.appendChild(progTop);
      progWrap.appendChild(track);

      card.appendChild(top);
      card.appendChild(email);
      if (metaRow) card.appendChild(metaRow);
      card.appendChild(progWrap);
      frag.appendChild(card);
    });
    els.refGrid.replaceChildren(frag);
  }

  function renderLogsAndResults() {
    const logs = (state.data && state.data.logs) || [];
    els.logCountLabel.textContent = `${logs.length} dòng`;
    const logFrag = document.createDocumentFragment();
    logs.forEach((entry) => {
      const line = document.createElement("div");
      line.className = `log-line is-${entry.level || "info"}`;
      const tm = document.createElement("span");
      tm.className = "log-time";
      tm.textContent = `[${entry.time}]`;
      const msg = document.createElement("span");
      msg.className = "log-msg";
      msg.textContent = maskEmailsInText(entry.message);
      line.appendChild(tm);
      line.appendChild(msg);
      logFrag.appendChild(line);
    });
    els.logConsole.replaceChildren(logFrag);
    els.logConsole.scrollTop = els.logConsole.scrollHeight;

    const results = (state.data && state.data.results) || [];
    if (!results.length) {
      const box = document.createElement("div");
      box.className = "empty-box";
      box.textContent = "Chưa có dòng kết quả nào trong ket_qua.txt.";
      els.resultList.replaceChildren(box);
      return;
    }

    const resFrag = document.createDocumentFragment();
    results.slice().reverse().forEach((r) => {
      const row = document.createElement("div");
      row.className = "result-row";
      const top = document.createElement("div");
      top.className = "result-row-top";
      const email = document.createElement("span");
      email.textContent = displayEmail(r.email);
      const deferredRes = r.status === "fail" && isDeferredPassword(r.error);
      const isCreatedSubFail = r.status === "fail" && Boolean(r.created);
      const chip = document.createElement("span");
      chip.className = `status-chip ${
        r.status === "done"
          ? "is-done"
          : r.status === "created"
            ? "is-created"
            : (deferredRes || isCreatedSubFail)
              ? "is-warn"
              : "is-fail"
      }`;
      chip.textContent = r.status === "created"
        ? "ĐÃ TẠO"
        : (isCreatedSubFail || deferredRes)
          ? "ĐÃ TẠO • LỖI PHỤ"
          : r.status.toUpperCase();
      top.appendChild(email);
      top.appendChild(chip);

      const meta = document.createElement("div");
      meta.className = "result-row-meta";
      if (r.status === "done") {
        meta.textContent = `MK: ${displayPassword(r.password || "-")} | Ref: ${r.my_ref || "-"} | Đã nhập: ${displayRedeemed(r.redeemed || "-")} | ${r.instance || "-"} | ${r.time}`;
      } else if (r.status === "created") {
        meta.textContent = `${r.note || "Tạo tài khoản Muse thành công"} | Ref: ${r.my_ref || "-"} | Đã nhập: ${displayRedeemed(r.redeemed || "-")} | ${r.instance || "-"} | ${r.time}`;
      } else {
        const refParts = [];
        if (r.my_ref) refParts.push(`Ref: ${r.my_ref}`);
        if (r.redeemed) refParts.push(`Đã nhập: ${displayRedeemed(r.redeemed)}`);
        const refStr = refParts.length ? ` | ${refParts.join(" | ")}` : "";
        meta.textContent = `Bước: ${r.step}${refStr} | ${maskEmailsInText(r.error)} | ${r.time}`;
      }
      row.appendChild(top);
      row.appendChild(meta);
      resFrag.appendChild(row);
    });
    els.resultList.replaceChildren(resFrag);
  }

  function renderInstances() {
    const items = (state.data && state.data.instances) || [];
    if (!items.length) {
      const box = document.createElement("div");
      box.className = "empty-box";
      box.textContent = "Không đọc được danh sách giả lập BlueStacks.";
      els.instanceGrid.replaceChildren(box);
      return;
    }

    const frag = document.createDocumentFragment();
    items.forEach((vm) => {
      const card = document.createElement("div");
      card.className = "instance-card";

      const top = document.createElement("div");
      top.className = "instance-top";
      const title = document.createElement("span");
      title.className = "instance-title";
      title.textContent = vm.is_master ? `${vm.display_name} (Gốc)` : `Tab ${vm.display_name}`;

      const badge = document.createElement("span");
      badge.className = `status-chip ${vm.is_master ? "is-done" : vm.is_running ? "is-running" : ""}`;
      badge.textContent = vm.is_master ? "Bảo vệ" : vm.is_running ? "Đang bật" : "Đang tắt";
      top.appendChild(title);
      top.appendChild(badge);

      const meta = document.createElement("div");
      meta.className = "instance-meta";
      meta.textContent = `ID: ${vm.instance}  •  ADB: ${vm.adb_port || "-"}`;

      card.appendChild(top);
      card.appendChild(meta);

      if (!vm.is_master) {
        const ownerLine = document.createElement("div");
        ownerLine.className = "instance-meta";
        ownerLine.textContent = vm.owner
          ? `Chủ tab: ${displayEmail(vm.owner)}`
          : "Chủ tab: Trống (chưa gắn nick)";
        card.appendChild(ownerLine);

        const isDeleting = state.deletingInsts.has(vm.instance);
        const isConfirming = !isDeleting && state.confirmDeleteInst === vm.instance;
        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = isConfirming
          ? "btn-outline btn-retry-failed btn-sm"
          : "btn-outline btn-sm";
        delBtn.textContent = isDeleting
          ? "Đang xóa..."
          : isConfirming
            ? "Bấm lại để xác nhận xóa"
            : "Tắt & Xóa giả lập";
        delBtn.disabled = Boolean(state.data && state.data.running) || isDeleting;
        delBtn.addEventListener("click", async () => {
          if (state.deletingInsts.has(vm.instance)) return;
          if (state.confirmDeleteInst !== vm.instance) {
            state.confirmDeleteInst = vm.instance;
            if (state.confirmDeleteTimer) clearTimeout(state.confirmDeleteTimer);
            state.confirmDeleteTimer = setTimeout(() => {
              if (state.confirmDeleteInst === vm.instance) {
                state.confirmDeleteInst = null;
                renderInstances();
              }
            }, 5000);
            renderInstances();
            return;
          }

          if (state.confirmDeleteTimer) {
            clearTimeout(state.confirmDeleteTimer);
            state.confirmDeleteTimer = null;
          }
          state.confirmDeleteInst = null;
          state.deletingInsts.add(vm.instance);
          renderInstances();
          try {
            const next = await api("/api/instances/delete", {
              method: "POST",
              body: JSON.stringify({ instance: vm.instance }),
            });
            state.data = next;
            showToast(`Đã xóa giả lập ${vm.instance}`);
          } catch (err) {
            showToast(err.message);
          } finally {
            state.deletingInsts.delete(vm.instance);
            renderAll();
          }
        });
        card.appendChild(delBtn);
      }

      frag.appendChild(card);
    });
    els.instanceGrid.replaceChildren(frag);
  }

  function renderDrawer() {
    if (!state.drawerEmail || !state.data) return;
    const acc = (state.data.accounts || []).find((a) => a.address === state.drawerEmail);
    if (!acc) return;

    const deferredPw = acc.status === "fail" && isDeferredPassword(acc.error_message);
    els.drawerEmail.textContent = displayEmail(acc.address);
    els.drawerStatusChip.className = deferredPw ? "status-chip is-warn" : `status-chip is-${acc.status}`;
    els.drawerStatusChip.textContent = statusLabel(acc.status, acc.error_message, acc.user_note);

    const frag = document.createDocumentFragment();

    // Registration Info Grid
    const kv = document.createElement("div");
    kv.className = "kv-grid";
    const redeemedDrawer = acc.redeemed_code
      ? (acc.redeemed_code === "ALREADY_REDEEMED" ? "Đã nhập (trước đó)" : acc.redeemed_code)
      : "—";
    const isCreatedFlag = Boolean(acc.account_created || acc.status === "done" || acc.status === "created");
    const fields = [
      ["Loại mail", acc.provider === "mailtm" ? "TempMail (mail.tm)" : "Hotmail / Outlook"],
      ["Mốc tạo tài khoản", isCreatedFlag ? "Đã tạo thành công (đã ghim)" : "Chưa tạo xong"],
      ["Giả lập / Tab", acc.instance || "—"],
      ["Mật khẩu Muse", acc.password ? displayPassword(acc.password) : "—"],
      ...(acc.provider === "mailtm" && acc.mail_password
        ? [["MK TempMail", displayPassword(acc.mail_password)]]
        : []),
      ["Mã mời riêng", acc.own_ref || "—"],
      ["Đã nhập mã mời", redeemedDrawer],
      ["OTP Đăng ký", acc.signup_otp || "—"],
      ["OTP Reset MK", acc.reset_otp || "—"],
      ["Tên / Ngày sinh", [acc.full_name, acc.dob].filter(Boolean).join(" • ") || "—"],
      ["Múi giờ lúc tạo", acc.created_tz || "—"],
      ["Tạo lúc", acc.created_at || "—"],
      ["Hoàn thành lúc", acc.completed_at || "—"],
      [
        "Mốc 48 giờ",
        acc.age_hours !== null && acc.age_hours !== undefined
          ? `${acc.over_48h ? "Quá 48h" : "Trong 48h"} (${formatAgeLabel(acc.age_hours)})`
          : "—",
      ],
      ["Ghi chú", acc.user_note || "—"],
    ];
    fields.forEach(([k, v]) => {
      const box = document.createElement("div");
      box.className = "kv-item";
      const kEl = document.createElement("div");
      kEl.className = "kv-key";
      kEl.textContent = k;
      const vEl = document.createElement("div");
      vEl.className = "kv-val";
      vEl.textContent = v;
      box.appendChild(kEl);
      box.appendChild(vEl);
      kv.appendChild(box);
    });
    frag.appendChild(kv);

    if (acc.error_message) {
      const errBox = document.createElement("div");
      errBox.className = "error-banner";
      errBox.textContent = `${acc.error_step}: ${acc.error_message}`;
      frag.appendChild(errBox);
    }

    const quickActions = document.createElement("div");
    quickActions.className = "selection-actions";
    const drawerOpenBtn = document.createElement("button");
    drawerOpenBtn.type = "button";
    drawerOpenBtn.className = "btn-outline btn-open-acc btn-sm";
    drawerOpenBtn.textContent = "Mở nick";
    drawerOpenBtn.disabled = Boolean(state.data && state.data.running);
    drawerOpenBtn.addEventListener("click", () => {
      closeDrawer();
      openAccounts([acc.address]);
    });
    const drawerCopyMail = document.createElement("button");
    drawerCopyMail.type = "button";
    drawerCopyMail.className = "btn-outline btn-sm";
    drawerCopyMail.textContent = "Copy Mail";
    drawerCopyMail.addEventListener("click", () => copyAccounts([acc.address], "email"));
    const drawerCopyFull = document.createElement("button");
    drawerCopyFull.type = "button";
    drawerCopyFull.className = "btn-outline btn-continue-sub btn-sm";
    drawerCopyFull.textContent = acc.provider === "mailtm" ? "Copy email|mk" : "Copy Full (OAuth2)";
    drawerCopyFull.addEventListener("click", () => copyAccounts([acc.address], "full"));
    const drawerOtpBtn = document.createElement("button");
    drawerOtpBtn.type = "button";
    drawerOtpBtn.className = "btn-outline btn-otp-trigger btn-sm";
    drawerOtpBtn.textContent = "Đọc OTP";
    drawerOtpBtn.addEventListener("click", () => {
      closeDrawer();
      openOtpModal(acc.address, true);
    });
    quickActions.appendChild(drawerOpenBtn);
    quickActions.appendChild(drawerOtpBtn);
    if (acc.status === "created" || acc.status === "done") {
      const drawerCheckVideoBtn = document.createElement("button");
      drawerCheckVideoBtn.type = "button";
      drawerCheckVideoBtn.className = "btn-outline btn-check-video btn-sm";
      drawerCheckVideoBtn.textContent = "Check tạo video";
      drawerCheckVideoBtn.disabled = Boolean(state.data && state.data.running);
      drawerCheckVideoBtn.addEventListener("click", () => checkVideoAccounts([acc.address]));
      quickActions.appendChild(drawerCheckVideoBtn);
    }
    quickActions.appendChild(drawerCopyMail);
    quickActions.appendChild(drawerCopyFull);
    if ((acc.status === "fail" || acc.status === "created") && !(state.data && state.data.running)) {
      const retryOneBtn = document.createElement("button");
      retryOneBtn.type = "button";
      retryOneBtn.className = acc.status === "created"
        ? "btn-outline btn-continue-sub btn-sm"
        : "btn-outline btn-retry-failed btn-sm";
      retryOneBtn.textContent = acc.status === "created" ? "Chạy tiếp bước phụ" : "Chạy lại tài khoản này";
      retryOneBtn.addEventListener("click", () => {
        closeDrawer();
        startRun([acc.address], { forceSingle: true });
      });
      quickActions.appendChild(retryOneBtn);
    }
    frag.appendChild(quickActions);

    const statusBar = document.createElement("div");
    statusBar.className = "status-assign-group";
    const statusSel = document.createElement("select");
    statusSel.className = "select-sm";
    [
      ["dead", "Acc chết / Bị quét"],
      ["verify", "Chờ xác minh"],
      ["created", "Đã tạo thành công"],
      ["done", "Hoàn thành"],
      ["pending", "Chờ chạy"],
      ["auto", "Tự động theo kết quả"],
    ].forEach(([val, lbl]) => {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = lbl;
      if ((acc.manual_status || acc.status) === val) opt.selected = true;
      statusSel.appendChild(opt);
    });
    const statusApplyBtn = document.createElement("button");
    statusApplyBtn.type = "button";
    statusApplyBtn.className = "btn-outline btn-sm";
    statusApplyBtn.textContent = "Đổi trạng thái";
    statusApplyBtn.addEventListener("click", () => updateAccountsStatus([acc.address], statusSel.value));
    statusBar.appendChild(statusSel);
    statusBar.appendChild(statusApplyBtn);
    frag.appendChild(statusBar);

    const noteBar = document.createElement("div");
    noteBar.className = "note-assign-group";
    const noteInput = document.createElement("input");
    noteInput.type = "text";
    noteInput.className = "input-sm drawer-note-input";
    noteInput.maxLength = 240;
    noteInput.placeholder = "Nhập ghi chú cho tài khoản này...";
    noteInput.value = acc.user_note || "";
    const noteSaveBtn = document.createElement("button");
    noteSaveBtn.type = "button";
    noteSaveBtn.className = "btn-outline btn-sm";
    noteSaveBtn.textContent = "Lưu ghi chú";
    noteSaveBtn.addEventListener("click", () => {
      noteInput.blur();
      updateAccountsNote([acc.address], noteInput.value);
    });
    const isDrawerRed = acc.note_color === "red";
    const noteRedBtn = document.createElement("button");
    noteRedBtn.type = "button";
    noteRedBtn.className = isDrawerRed
      ? "btn-outline btn-sm btn-red-flag is-active"
      : "btn-outline btn-sm btn-red-flag";
    noteRedBtn.textContent = isDrawerRed ? "Bỏ tô đỏ" : "Tô đỏ";
    noteRedBtn.addEventListener("click", () => {
      noteInput.blur();
      updateAccountsNote([acc.address], noteInput.value, isDrawerRed ? "" : "red");
    });
    noteInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        noteInput.blur();
        updateAccountsNote([acc.address], noteInput.value);
      }
    });
    noteBar.appendChild(noteInput);
    noteBar.appendChild(noteSaveBtn);
    noteBar.appendChild(noteRedBtn);
    if (acc.user_note || isDrawerRed) {
      const noteClearBtn = document.createElement("button");
      noteClearBtn.type = "button";
      noteClearBtn.className = "btn-outline btn-sm";
      noteClearBtn.textContent = "Xóa";
      noteClearBtn.addEventListener("click", () => {
        noteInput.blur();
        updateAccountsNote([acc.address], "", "");
      });
      noteBar.appendChild(noteClearBtn);
    }
    frag.appendChild(noteBar);

    if (acc.error_screenshot) {
      const img = document.createElement("img");
      img.className = "error-shot-img";
      img.alt = "Ảnh màn hình tại thời điểm lỗi";
      img.src = `/api/errors/${encodeURIComponent(acc.error_screenshot)}?t=${Date.now()}`;
      frag.appendChild(img);
    }

    // 13-step Checklist
    const title = document.createElement("div");
    title.className = "field-label";
    title.textContent = "Tiến trình 13 bước chi tiết";
    frag.appendChild(title);

    const checklist = document.createElement("div");
    checklist.className = "step-checklist";
    (state.data.steps_catalog || []).forEach((s) => {
      const st = (acc.steps && acc.steps[s.key]) || "pending";
      const item = document.createElement("div");
      item.className = `step-check-item is-${st}`;
      const num = document.createElement("span");
      num.className = "mono";
      num.textContent = `${String(s.index).padStart(2, "0")}.`;
      const lbl = document.createElement("span");
      lbl.textContent = s.label;
      item.appendChild(num);
      item.appendChild(lbl);
      checklist.appendChild(item);
    });
    frag.appendChild(checklist);

    els.drawerBody.replaceChildren(frag);
  }

  function openDrawer(email) {
    state.drawerEmail = email;
    els.drawerBackdrop.hidden = false;
    els.detailDrawer.hidden = false;
    renderDrawer();
  }

  function closeDrawer() {
    state.drawerEmail = null;
    els.drawerBackdrop.hidden = true;
    els.detailDrawer.hidden = true;
  }

  function renderAll() {
    updateBatchFilterPill();
    renderTopAndKpi();
    renderAccounts();
    renderRefs();
    renderLogsAndResults();
    renderInstances();
    const typingInDrawer =
      document.activeElement &&
      els.detailDrawer.contains(document.activeElement) &&
      document.activeElement.tagName === "INPUT";
    if (state.drawerEmail && !typingInDrawer) renderDrawer();
  }

  /* ---------- Actions & Polling ---------- */
  async function refreshState() {
    try {
      state.data = await api("/api/state");
      state.pollFailures = 0;
      renderAll();
      schedulePoll();
    } catch (err) {
      state.pollFailures = (state.pollFailures || 0) + 1;
      if (state.pollFailures >= 2) {
        showToast(err.message);
      }
      schedulePoll();
    }
  }

  function schedulePoll() {
    if (state.pollTimer) clearTimeout(state.pollTimer);
    const delay = state.data && state.data.running ? 1200 : 5000;
    state.pollTimer = setTimeout(refreshState, delay);
  }

  async function updateAccountsStatus(emails, status) {
    if (!emails || !emails.length) {
      showToast("Chưa chọn tài khoản nào.");
      return;
    }
    try {
      const res = await api("/api/accounts/status", {
        method: "POST",
        body: JSON.stringify({ emails, status }),
      });
      state.data = res.state;
      renderAll();
      const label = status === "auto" ? "Tự động theo kết quả" : statusLabel(status);
      showToast(`Đã chuyển ${res.updated} tài khoản sang: ${label}`);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function updateAccountsNote(emails, note, color = undefined) {
    if (!emails || !emails.length) {
      showToast("Chưa chọn tài khoản nào.");
      return;
    }
    try {
      const cleanNote = String(note || "").trim();
      const payload = { emails, note: cleanNote };
      if (color !== undefined) payload.color = color;
      const res = await api("/api/accounts/note", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.data = res.state;
      renderAll();
      if (color === "red") {
        showToast(`Đã tô đỏ & cập nhật ${res.updated} tài khoản`);
      } else if (color === "" && !cleanNote) {
        showToast(`Đã xóa ghi chú cho ${res.updated} tài khoản`);
      } else if (color === "") {
        showToast(`Đã bỏ tô đỏ cho ${res.updated} tài khoản`);
      } else {
        showToast(
          cleanNote
            ? `Đã lưu ghi chú cho ${res.updated} tài khoản`
            : `Đã xóa ghi chú cho ${res.updated} tài khoản`
        );
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  async function openAccounts(emails) {
    if (!emails || !emails.length) {
      showToast("Chưa chọn tài khoản nào.");
      return;
    }
    if (emails.length > 5) {
      showToast("Chỉ mở tối đa 5 nick cùng lúc.");
      return;
    }
    try {
      const res = await api("/api/accounts/open", {
        method: "POST",
        body: JSON.stringify({
          emails,
          arrange_windows: Boolean(els.cfgArrangeWindows && els.cfgArrangeWindows.checked),
        }),
      });
      state.data = res.state;
      renderAll();
      schedulePoll();
      showToast(`Đang mở ${res.started} nick (tự clone, VPN US, múi giờ US, tự login)...`);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function checkVideoAccounts(emails) {
    if (!emails || !emails.length) {
      showToast("Chưa chọn tài khoản nào.");
      return;
    }
    try {
      const res = await api("/api/accounts/check-video", {
        method: "POST",
        body: JSON.stringify({
          emails,
          jobs: Number(els.cfgJobs.value) || 2,
          keep_vm: Boolean(els.cfgDeleteVm && !els.cfgDeleteVm.checked),
          arrange_windows: Boolean(els.cfgArrangeWindows && els.cfgArrangeWindows.checked),
        }),
      });
      state.data = res.state;
      if (Array.isArray(res.started_emails) && res.started_emails.length > 0) {
        state.trackedBatchEmails = new Set(res.started_emails.map((e) => String(e).toLowerCase()));
        setAccountFilter("batch", { clearSelection: true, render: false });
      } else {
        state.selectedEmails.clear();
      }
      renderAll();
      schedulePoll();
      const skipParts = [];
      if (res.skipped_can_video > 0) skipParts.push(`${res.skipped_can_video} nick đã tạo được video`);
      if (res.skipped_not_created > 0) skipParts.push(`${res.skipped_not_created} nick chưa tạo`);
      const skipMsg = skipParts.length
        ? ` (bỏ qua ${skipParts.join(", ")})`
        : res.skipped > 0
          ? ` (bỏ qua ${res.skipped} nick)`
          : "";
      showToast(`Đang check tạo video cho ${res.started} nick${skipMsg}...`);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function copyAccounts(emails, fmt) {
    if (!emails || !emails.length) {
      showToast("Chưa chọn tài khoản nào.");
      return;
    }
    try {
      const res = await api("/api/accounts/export", {
        method: "POST",
        body: JSON.stringify({ emails, format: fmt }),
      });
      const label = fmt === "full"
        ? `Đã sao chép ${res.count} tài khoản full (gồm OAuth2)`
        : `Đã sao chép ${res.count} email`;
      await copyText(res.text, label);
    } catch (err) {
      showToast(err.message);
    }
  }

  async function startRun(specificEmails = null, opts = {}) {
    const forceSingle = Boolean(opts && opts.forceSingle);
    const specificStatuses = Array.isArray(opts && opts.statuses) ? opts.statuses : null;
    const hasStatuses = Boolean(specificStatuses && specificStatuses.length > 0);
    if (state.data && state.data.running && !specificEmails && !hasStatuses) {
      try {
        const res = await api("/api/stop", { method: "POST", body: "{}" });
        state.data = res.state;
        renderAll();
        showToast("Đã gửi lệnh dừng.");
      } catch (err) {
        showToast(err.message);
      }
      return;
    }

    const jobs = Math.max(1, Math.min(MAX_JOBS, Number(els.cfgJobs.value) || 2));
    els.cfgJobs.value = String(jobs);
    const mailMode = els.cfgMailMode ? els.cfgMailMode.value : "hotmail";
    const tempmailCount = els.cfgTempmailCount
      ? Math.max(1, Math.min(500, Number(els.cfgTempmailCount.value) || 5))
      : 5;
    if (els.cfgTempmailCount) els.cfgTempmailCount.value = String(tempmailCount);

    const mc = (state.data && state.data.mail_counts) || {};
    const hotmailCount = Number(mc.hotmail !== undefined ? mc.hotmail : ((state.data && state.data.counts && state.data.counts.total) || 0));
    if (mailMode === "hotmail" && (!specificEmails || !specificEmails.length) && !hasStatuses && hotmailCount === 0) {
      showToast("Chế độ Hotmail/Outlook cần nhập email|mk|oauth trước khi chạy.");
      openImportMailModal();
      return;
    }

    const selectedList = Array.isArray(specificEmails) && specificEmails.length > 0
      ? (state.data?.accounts || []).filter((a) => specificEmails.includes(a.address))
      : [];
    const anySelectedCreated =
      selectedList.length > 0 && selectedList.some((a) => a.status === "created");
    const statusIncludesCreated =
      hasStatuses && specificStatuses.some((s) => s === "created" || SUB_STAGE_KEYS.has(s));
    const statusIncludesTerminal =
      hasStatuses && specificStatuses.some((s) => s === "done" || s === "dead" || s === "verify");
    const payload = {
      jobs,
      password: els.cfgPassword.value.trim() || "LamDung134",
      max_retries: Math.max(1, Math.min(50, Number(els.cfgRetries.value) || 20)),
      mode: els.cfgMode.value,
      mail_mode: mailMode,
      tempmail_count: tempmailCount,
      arrange_windows: els.cfgArrangeWindows.checked,
      keep_vm: !els.cfgDeleteVm.checked,
      skip_created: (forceSingle || anySelectedCreated || statusIncludesCreated)
        ? false
        : (els.cfgSkipCreated ? els.cfgSkipCreated.checked : true),
      force: forceSingle || statusIncludesTerminal || !els.cfgSkipDone.checked,
      emails: specificEmails,
      statuses: hasStatuses ? specificStatuses : null,
    };
    try {
      const res = await api("/api/run", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.data = res.state;
      const startedList =
        Array.isArray(res.started_emails) && res.started_emails.length > 0
          ? res.started_emails
          : Array.isArray(specificEmails)
            ? specificEmails
            : [];
      if (res.mail_mode === "tempmail") {
        state.trackedBatchEmails.clear();
        state.selectedEmails.clear();
      } else if (startedList.length > 0) {
        state.trackedBatchEmails = new Set(startedList.map((e) => String(e).toLowerCase()));
        if ((Array.isArray(specificEmails) && specificEmails.length > 0) || hasStatuses || state.accountFilters.size > 0) {
          setAccountFilter("batch", { clearSelection: true, render: false });
        } else {
          state.selectedEmails.clear();
        }
      }
      renderAll();
      schedulePoll();
      if (res.mail_mode === "tempmail") {
        showToast(`Đang chạy TempMail (mail.tm): tạo ${res.started} nick (${jobs} luồng)...`);
      } else {
        const skipMsg = res.skipped > 0 ? ` (bỏ qua ${res.skipped} nick đã xong/đã tạo)` : "";
        showToast(`Đã bắt đầu chạy ${res.started} tài khoản (${jobs} luồng)${skipMsg}.`);
      }
    } catch (err) {
      showToast(err.message);
    }
  }

  /* ---------- Modals: Import Mail / Export File / Read OTP ---------- */
  function updateImportMailPreview() {
    if (!els.importMailTextarea || !els.importMailPreview) return;
    const lines = els.importMailTextarea.value
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter((s) => s && !s.startsWith("#"));
    els.importMailPreview.textContent = `${lines.length} dòng`;
  }

  function openImportMailModal() {
    if (!els.importMailModal) return;
    if (els.importMailError) {
      els.importMailError.hidden = true;
      els.importMailError.textContent = "";
    }
    updateImportMailPreview();
    els.importMailModal.hidden = false;
    if (els.importMailTextarea) els.importMailTextarea.focus();
  }

  function closeImportMailModal() {
    if (els.importMailModal) els.importMailModal.hidden = true;
  }

  async function submitImportMail() {
    if (!els.importMailTextarea) return;
    const modeRadio = document.querySelector('input[name="import-mode"]:checked');
    const mode = modeRadio ? modeRadio.value : "append";
    if (els.importMailError) els.importMailError.hidden = true;
    els.importMailSubmit.disabled = true;
    try {
      const res = await api("/api/accounts/import", {
        method: "POST",
        body: JSON.stringify({ text: els.importMailTextarea.value, mode }),
      });
      state.data = res.state;
      renderAll();
      closeImportMailModal();
      showToast(`Đã nhập +${res.added} Hotmail (bỏ qua ${res.skipped_dup} trùng). Tổng: ${res.total_hotmail}`);
    } catch (err) {
      if (els.importMailError) {
        els.importMailError.textContent = err.message;
        els.importMailError.hidden = false;
      } else {
        showToast(err.message);
      }
    } finally {
      els.importMailSubmit.disabled = false;
    }
  }

  function openExportFileModal() {
    if (!els.exportFileModal) return;
    if (els.exportFileError) {
      els.exportFileError.hidden = true;
      els.exportFileError.textContent = "";
    }
    const allCount = ((state.data && state.data.accounts) || []).length;
    const filtCount = filteredAccountsList().length;
    if (els.exportFileSummary) {
      els.exportFileSummary.textContent = `Tổng ${allCount} tài khoản (${filtCount} khớp bộ lọc hiện tại)`;
    }
    els.exportFileModal.hidden = false;
  }

  function closeExportFileModal() {
    if (els.exportFileModal) els.exportFileModal.hidden = true;
  }

  async function downloadExportFile(fmt) {
    const filteredOnly = Boolean(els.exportFilteredOnly && els.exportFilteredOnly.checked);
    const includeOauth = Boolean(!els.exportIncludeOauth || els.exportIncludeOauth.checked);
    const emails = filteredOnly ? filteredAccountsList().map((a) => a.address) : null;
    if (els.exportFileError) els.exportFileError.hidden = true;
    try {
      let res;
      try {
        res = await fetch("/api/accounts/export-file", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ format: fmt, emails, include_oauth: includeOauth }),
        });
      } catch {
        throw new Error("Không kết nối được máy chủ Muse Tool để xuất file.");
      }
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || `Lỗi xuất file (${res.status})`);
      }
      const blob = await res.blob();
      const disp = res.headers.get("Content-Disposition") || "";
      const match = /filename="([^"]+)"/i.exec(disp);
      const filename = match ? match[1] : `muse_accounts.${fmt}`;
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      closeExportFileModal();
      showToast(`Đã tải xuống ${filename}`);
    } catch (err) {
      if (els.exportFileError) {
        els.exportFileError.textContent = err.message;
        els.exportFileError.hidden = false;
      } else {
        showToast(err.message);
      }
    }
  }

  function getOrderedCheckedEmails() {
    const accs = (state.data && state.data.accounts) || [];
    const ordered = accs
      .filter((a) => state.selectedEmails.has(a.address))
      .map((a) => a.address);
    if (ordered.length) return ordered;
    return Array.from(state.selectedEmails);
  }

  function normalizeOtpRawLines(raw) {
    const lines = String(raw || "")
      .replace(/[\ufeff\u200b\u200c\u200d\u2060]/g, "")
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter((s) => s && !s.startsWith("#"));
    if (!lines.length) return "";
    let line = lines[0];
    if (lines.length > 1 && line.includes("@") && !lines.slice(1).some((n) => n.includes("@"))) {
      for (let i = 1; i < lines.length; i += 1) {
        const nxt = lines[i];
        if (/[|;:,/]$/.test(line) || /^[|;:,/]/.test(nxt)) {
          line += nxt;
        } else if (/^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(nxt) || /^(M\.|0\.A|1\.A)/.test(nxt)) {
          line += `|${nxt}`;
        } else {
          line += nxt;
        }
      }
    }
    return line;
  }

  function previewOtpFormat(raw) {
    const line = normalizeOtpRawLines(raw);
    if (!line) return "Tự nhận diện định dạng";
    const hasUuid = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i.test(line);
    const hasMsToken = /(?:^|[|;,\t:/\s])(?:M\.|0\.A|1\.A)\S{20,}/.test(line);
    const isMsDomain = /@(?:outlook|hotmail|live|msn|windowslive)\./i.test(line);
    if (hasUuid && hasMsToken) return "Hotmail/Outlook OAuth2";
    if (hasUuid) return "Hotmail/Outlook OAuth2";
    const sep = line.includes("|") ? "|" : line.includes(";") ? ";" : line.includes("\t") ? "\t" : line.includes(",") ? "," : (line.includes(":") && !line.includes(" ")) ? ":" : " ";
    const parts = line.split(sep).map((s) => s.trim()).filter(Boolean);
    if (parts.length === 1) return isMsDomain ? "Hotmail (tra danh sách)" : "Tra từ danh sách";
    if (isMsDomain) return "Hotmail (thiếu OAuth2)";
    return "TempMail (mail.tm)";
  }

  function updateOtpDetectPreview() {
    if (!els.otpDetectPreview || !els.otpInput) return;
    els.otpDetectPreview.textContent = previewOtpFormat(els.otpInput.value);
  }

  function extractOtpEmailHint(raw) {
    const m = String(raw || "").match(/[^\s"'<>|,;]+@[^\s"'<>|,;]+\.[^\s"'<>|,;]+/);
    return m ? m[0].toLowerCase() : "";
  }

  function renderOtpSelectedChips(emails = state.otpModalEmails, activeEmail = state.otpActiveEmail) {
    if (!els.otpSelectedChips) return;
    const list = Array.isArray(emails) ? emails.filter(Boolean) : [];
    if (!list.length) {
      els.otpSelectedChips.hidden = true;
      els.otpSelectedChips.replaceChildren();
      return;
    }
    const activeLow = String(activeEmail || "").toLowerCase();
    const frag = document.createDocumentFragment();
    list.forEach((em) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = em.toLowerCase() === activeLow ? "otp-chip is-active" : "otp-chip";
      btn.textContent = displayEmail(em);
      btn.title = `Đọc OTP cho ${em}`;
      btn.addEventListener("click", () => {
        state.otpActiveEmail = em;
        if (els.otpInput) els.otpInput.value = em;
        renderOtpSelectedChips(list, em);
        updateOtpDetectPreview();
        readOtpNow();
      });
      frag.appendChild(btn);
    });
    els.otpSelectedChips.replaceChildren(frag);
    els.otpSelectedChips.hidden = false;
  }

  function getFilteredOtpAccounts(query = "") {
    const accs = (state.data && state.data.accounts) || [];
    const q = String(query || "").trim().toLowerCase();
    const checkedSet = state.selectedEmails;
    let list = accs;
    if (q) {
      list = accs.filter((a) => {
        const lineStr = `#${a.line}`;
        return (
          a.address.toLowerCase().includes(q) ||
          lineStr.includes(q) ||
          String(a.line) === q ||
          (a.own_ref || "").toLowerCase().includes(q) ||
          (a.user_note || "").toLowerCase().includes(q)
        );
      });
    } else if (checkedSet.size > 0) {
      list = [...accs].sort((a, b) => {
        const ca = checkedSet.has(a.address) ? 0 : 1;
        const cb = checkedSet.has(b.address) ? 0 : 1;
        return ca - cb || a.line - b.line;
      });
    }
    return list;
  }

  function hideOtpSuggestions() {
    if (els.otpAccountSuggestions) els.otpAccountSuggestions.hidden = true;
  }

  function selectOtpAccount(acc) {
    if (!acc) return;
    state.otpActiveEmail = acc.address;
    if (els.otpInput) els.otpInput.value = acc.address;
    if (els.otpAccountSearch) els.otpAccountSearch.value = "";
    hideOtpSuggestions();
    renderOtpSelectedChips(state.otpModalEmails, state.otpActiveEmail);
    updateOtpDetectPreview();
    readOtpNow();
  }

  function renderOtpSuggestions(query = "", forceShow = false) {
    if (!els.otpAccountSuggestions) return;
    if (!forceShow) {
      hideOtpSuggestions();
      return;
    }
    const matches = getFilteredOtpAccounts(query);
    const total = matches.length;
    const shown = matches.slice(0, 40);
    const frag = document.createDocumentFragment();
    if (!shown.length) {
      const empty = document.createElement("div");
      empty.className = "otp-suggestion-empty";
      empty.textContent = "Không tìm thấy tài khoản khớp từ khóa.";
      frag.appendChild(empty);
    } else {
      shown.forEach((acc) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "otp-suggestion-item";
        const main = document.createElement("span");
        main.className = "otp-suggestion-main";
        const tag = acc.provider === "mailtm" ? "mail.tm" : "Hotmail";
        const checkedMark = state.selectedEmails.has(acc.address) ? "✓ " : "";
        main.textContent = `${checkedMark}#${acc.line} ${displayEmail(acc.address)}`;
        const meta = document.createElement("span");
        meta.className = "otp-suggestion-meta";
        meta.textContent = `${tag} • ${statusLabel(acc.status, acc.error_message, acc.user_note, acc)}`;
        btn.appendChild(main);
        btn.appendChild(meta);
        btn.addEventListener("click", () => selectOtpAccount(acc));
        frag.appendChild(btn);
      });
      if (total > shown.length) {
        const more = document.createElement("div");
        more.className = "otp-suggestion-empty";
        more.textContent = `Còn ${total - shown.length} tài khoản khác — gõ thêm email hoặc #STT để lọc.`;
        frag.appendChild(more);
      }
    }
    els.otpAccountSuggestions.replaceChildren(frag);
    els.otpAccountSuggestions.hidden = false;
  }

  function openOtpModal(prefillInput = "", autoRun = false, selectedList = null) {
    if (!els.otpModal) return;
    let nextInput = prefillInput;
    let shouldRun = Boolean(autoRun);
    if (Array.isArray(selectedList)) {
      state.otpModalEmails = selectedList.filter(Boolean);
    } else if (!nextInput && state.selectedEmails.size > 0) {
      state.otpModalEmails = getOrderedCheckedEmails();
      if (state.otpModalEmails.length > 0) {
        nextInput = state.otpModalEmails[0];
        shouldRun = true;
      }
    } else if (!nextInput) {
      state.otpModalEmails = [];
    } else {
      state.otpModalEmails = state.selectedEmails.size > 0 ? getOrderedCheckedEmails() : [];
    }

    state.otpActiveEmail = extractOtpEmailHint(nextInput) || "";
    if (els.otpInput && (nextInput || Array.isArray(selectedList))) {
      els.otpInput.value = nextInput || "";
    }
    if (els.otpAccountSearch) els.otpAccountSearch.value = "";
    hideOtpSuggestions();
    renderOtpSelectedChips(state.otpModalEmails, state.otpActiveEmail);

    if (els.otpError) {
      els.otpError.hidden = true;
      els.otpError.textContent = "";
    }
    if (!nextInput && els.otpResultBox) {
      els.otpResultBox.hidden = true;
    }
    updateOtpDetectPreview();
    els.otpModal.hidden = false;
    if (shouldRun && els.otpInput && els.otpInput.value.trim()) {
      readOtpNow();
    } else if (els.otpAccountSearch) {
      els.otpAccountSearch.focus();
    } else if (els.otpInput) {
      els.otpInput.focus();
    }
  }

  function closeOtpModal() {
    if (els.otpModal) els.otpModal.hidden = true;
  }

  function renderOtpResult(res) {
    if (!els.otpResultBox) return;
    const frag = document.createDocumentFragment();

    const hero = document.createElement("div");
    hero.className = "otp-hero";
    const meta = document.createElement("div");
    meta.className = "otp-hero-meta";
    const emailEl = document.createElement("div");
    emailEl.className = "otp-hero-email mono";
    emailEl.textContent = displayEmail(res.email || "");
    const subEl = document.createElement("div");
    subEl.className = "otp-hero-sub";
    const provBadge = document.createElement("span");
    provBadge.className = res.provider === "mailtm" ? "provider-badge is-mailtm" : "provider-badge is-hotmail";
    provBadge.textContent = res.provider_label || res.provider || "";
    const fmtSpan = document.createElement("span");
    fmtSpan.textContent = `Định dạng: ${res.detected_format || "-"}`;
    subEl.appendChild(provBadge);
    subEl.appendChild(fmtSpan);
    meta.appendChild(emailEl);
    meta.appendChild(subEl);
    hero.appendChild(meta);

    const codeWrap = document.createElement("div");
    codeWrap.className = "otp-code-wrap";
    if (res.latest_otp) {
      const codeEl = document.createElement("span");
      codeEl.className = "otp-code-big";
      codeEl.textContent = res.latest_otp;
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "btn-primary";
      copyBtn.textContent = "Copy OTP";
      copyBtn.addEventListener("click", () => copyText(res.latest_otp, `Đã sao chép OTP: ${res.latest_otp}`));
      codeWrap.appendChild(codeEl);
      codeWrap.appendChild(copyBtn);
    } else {
      const noOtp = document.createElement("span");
      noOtp.className = "status-chip is-warn";
      noOtp.textContent = "Chưa thấy mã OTP";
      codeWrap.appendChild(noOtp);
    }
    hero.appendChild(codeWrap);
    frag.appendChild(hero);

    const msgs = Array.isArray(res.messages) ? res.messages : [];
    if (!msgs.length) {
      const empty = document.createElement("div");
      empty.className = "empty-box";
      empty.textContent = "Hộp thư chưa có thư nào (hoặc không khớp bộ lọc người gửi).";
      frag.appendChild(empty);
    } else {
      const list = document.createElement("div");
      list.className = "otp-msg-list";
      msgs.forEach((m) => {
        const item = document.createElement("div");
        item.className = "otp-msg-item";
        const top = document.createElement("div");
        top.className = "otp-msg-top";
        const subj = document.createElement("span");
        subj.className = "otp-msg-subject";
        subj.textContent = m.subject || "(Không tiêu đề)";
        const dt = document.createElement("span");
        dt.className = "otp-msg-meta mono";
        dt.textContent = m.date || "";
        top.appendChild(subj);
        top.appendChild(dt);

        const sender = document.createElement("div");
        sender.className = "otp-msg-meta";
        sender.textContent = `Từ: ${m.from || "-"}`;

        item.appendChild(top);
        item.appendChild(sender);

        if (m.snippet) {
          const snip = document.createElement("div");
          snip.className = "otp-msg-snippet";
          snip.textContent = m.snippet;
          item.appendChild(snip);
        }

        if (Array.isArray(m.otps) && m.otps.length) {
          const codesRow = document.createElement("div");
          codesRow.className = "otp-msg-codes";
          m.otps.forEach((code) => {
            codesRow.appendChild(
              makePill(`OTP: ${code}`, "is-success mono", () => copyText(code, `Đã sao chép OTP: ${code}`))
            );
          });
          item.appendChild(codesRow);
        }
        list.appendChild(item);
      });
      frag.appendChild(list);
    }

    els.otpResultBox.replaceChildren(frag);
    els.otpResultBox.hidden = false;
  }

  async function readOtpNow() {
    if (!els.otpInput) return;
    const raw = els.otpInput.value.trim();
    if (!raw) {
      if (els.otpError) {
        els.otpError.textContent = "Vui lòng chọn hoặc dán thông tin mail trước.";
        els.otpError.hidden = false;
      }
      return;
    }
    const hintEmail = extractOtpEmailHint(raw);
    if (hintEmail) {
      state.otpActiveEmail = hintEmail;
      renderOtpSelectedChips(state.otpModalEmails, state.otpActiveEmail);
    }
    if (els.otpError) els.otpError.hidden = true;
    const origText = els.otpReadBtn.textContent;
    els.otpReadBtn.disabled = true;
    els.otpReadBtn.textContent = "Đang đọc...";
    try {
      const res = await api("/api/otp/read", {
        method: "POST",
        body: JSON.stringify({
          input: raw,
          limit: 8,
          sender_filter: els.otpSenderFilter ? els.otpSenderFilter.value.trim() : "",
        }),
      });
      renderOtpResult(res);
      if (res.latest_otp) {
        showToast(`Đã đọc OTP: ${res.latest_otp}`);
      } else {
        showToast("Đã tải hộp thư nhưng chưa thấy mã OTP.");
      }
    } catch (err) {
      if (els.otpResultBox) els.otpResultBox.hidden = true;
      if (els.otpError) {
        els.otpError.textContent = err.message;
        els.otpError.hidden = false;
      } else {
        showToast(err.message);
      }
    } finally {
      els.otpReadBtn.disabled = false;
      els.otpReadBtn.textContent = origText;
    }
  }

  function setHideCreds(hidden, shouldRender = true) {
    state.hideCreds = Boolean(hidden);
    localStorage.setItem(HIDE_CREDS_KEY, state.hideCreds ? "1" : "0");
    if (els.privacyToggle) {
      els.privacyToggle.classList.toggle("is-hidden", state.hideCreds);
      els.privacyToggle.setAttribute("aria-pressed", String(state.hideCreds));
    }
    if (els.privacyToggleLabel) {
      els.privacyToggleLabel.textContent = state.hideCreds ? "Hiện Mail/MK" : "Ẩn Mail/MK";
    }
    if (els.cfgPassword && state.hideCreds) {
      els.cfgPassword.type = "password";
    }
    if (shouldRender && state.data) renderAll();
  }

  function initPrivacy() {
    const saved = localStorage.getItem(HIDE_CREDS_KEY);
    setHideCreds(saved === "1", false);
    if (els.privacyToggle) {
      els.privacyToggle.addEventListener("click", () => {
        const next = !state.hideCreds;
        if (els.cfgPassword) {
          els.cfgPassword.type = next ? "password" : "text";
        }
        setHideCreds(next, true);
      });
    }
  }

  function initTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "dark" || saved === "light") {
      document.documentElement.setAttribute("data-theme", saved);
    }
    els.themeToggle.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem(THEME_KEY, next);
    });
  }

  function initMailMode() {
    const saved = localStorage.getItem(MAIL_MODE_KEY);
    if (els.cfgMailMode && (saved === "hotmail" || saved === "tempmail")) {
      els.cfgMailMode.value = saved;
    }
    syncMailModeUI();
  }

  function initEvents() {
    if (els.openOtpBtn) {
      els.openOtpBtn.addEventListener("click", () => {
        const checked = getOrderedCheckedEmails();
        if (checked.length > 0) {
          openOtpModal(checked[0], true, checked);
        } else {
          openOtpModal("", false, []);
        }
      });
    }
    if (els.readOtpSelectedBtn) {
      els.readOtpSelectedBtn.addEventListener("click", () => {
        const checked = getOrderedCheckedEmails();
        if (!checked.length) {
          showToast("Hãy tích chọn ít nhất 1 tài khoản để đọc OTP.");
          return;
        }
        openOtpModal(checked[0], true, checked);
      });
    }
    if (els.openExportBtn) {
      els.openExportBtn.addEventListener("click", openExportFileModal);
    }
    if (els.openImportMailBtn) {
      els.openImportMailBtn.addEventListener("click", openImportMailModal);
    }
    if (els.cfgMailMode) {
      els.cfgMailMode.addEventListener("change", () => {
        localStorage.setItem(MAIL_MODE_KEY, els.cfgMailMode.value);
        syncMailModeUI();
        renderTopAndKpi();
      });
    }
    if (els.cfgTempmailCount) {
      els.cfgTempmailCount.addEventListener("input", renderTopAndKpi);
    }

    if (els.importMailClose) els.importMailClose.addEventListener("click", closeImportMailModal);
    if (els.importMailCancel) els.importMailCancel.addEventListener("click", closeImportMailModal);
    if (els.importMailTextarea) els.importMailTextarea.addEventListener("input", updateImportMailPreview);
    if (els.importMailSubmit) els.importMailSubmit.addEventListener("click", submitImportMail);
    if (els.importMailModal) {
      els.importMailModal.addEventListener("click", (e) => {
        if (e.target === els.importMailModal) closeImportMailModal();
      });
    }

    if (els.exportFileClose) els.exportFileClose.addEventListener("click", closeExportFileModal);
    if (els.exportFileCancel) els.exportFileCancel.addEventListener("click", closeExportFileModal);
    if (els.exportCsvBtn) els.exportCsvBtn.addEventListener("click", () => downloadExportFile("csv"));
    if (els.exportTxtBtn) els.exportTxtBtn.addEventListener("click", () => downloadExportFile("txt"));
    if (els.exportFileModal) {
      els.exportFileModal.addEventListener("click", (e) => {
        if (e.target === els.exportFileModal) closeExportFileModal();
      });
    }

    if (els.otpModalClose) els.otpModalClose.addEventListener("click", closeOtpModal);
    if (els.otpModalCancel) els.otpModalCancel.addEventListener("click", closeOtpModal);
    if (els.otpModal) {
      els.otpModal.addEventListener("click", (e) => {
        if (e.target === els.otpModal) closeOtpModal();
        else if (els.otpPicker && !els.otpPicker.contains(e.target)) hideOtpSuggestions();
      });
    }
    if (els.otpAccountSearch) {
      els.otpAccountSearch.addEventListener("focus", () => {
        renderOtpSuggestions(els.otpAccountSearch.value, true);
      });
      els.otpAccountSearch.addEventListener("input", () => {
        renderOtpSuggestions(els.otpAccountSearch.value, true);
      });
      els.otpAccountSearch.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          const matches = getFilteredOtpAccounts(els.otpAccountSearch.value);
          if (matches.length) selectOtpAccount(matches[0]);
        } else if (e.key === "Escape") {
          e.stopPropagation();
          hideOtpSuggestions();
        }
      });
    }
    if (els.otpInput) {
      els.otpInput.addEventListener("input", () => {
        const hintEmail = extractOtpEmailHint(els.otpInput.value);
        state.otpActiveEmail = hintEmail;
        renderOtpSelectedChips(state.otpModalEmails, state.otpActiveEmail);
        updateOtpDetectPreview();
      });
      els.otpInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          readOtpNow();
        }
      });
    }
    document.querySelectorAll("[data-otp-sender]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-otp-sender]").forEach((b) => b.classList.remove("is-active"));
        btn.classList.add("is-active");
        if (els.otpSenderFilter) {
          els.otpSenderFilter.value = btn.getAttribute("data-otp-sender") || "";
        }
        if (els.otpInput && els.otpInput.value.trim() && els.otpResultBox && !els.otpResultBox.hidden) {
          readOtpNow();
        }
      });
    });
    if (els.otpReadBtn) els.otpReadBtn.addEventListener("click", readOtpNow);

    els.reloadBtn.addEventListener("click", async () => {
      try {
        state.data = await api("/api/reload", { method: "POST", body: "{}" });
        renderAll();
        showToast("Đã nạp lại dữ liệu");
      } catch (err) {
        showToast(err.message);
      }
    });

    els.jobsDec.addEventListener("click", () => {
      els.cfgJobs.value = String(Math.max(1, (Number(els.cfgJobs.value) || 2) - 1));
    });
    els.jobsInc.addEventListener("click", () => {
      els.cfgJobs.value = String(Math.min(MAX_JOBS, (Number(els.cfgJobs.value) || 2) + 1));
    });
    const clampJobsInput = () => {
      els.cfgJobs.value = String(Math.max(1, Math.min(MAX_JOBS, Number(els.cfgJobs.value) || 2)));
    };
    els.cfgJobs.addEventListener("change", clampJobsInput);
    els.cfgJobs.addEventListener("blur", clampJobsInput);

    els.togglePwVis.addEventListener("click", () => {
      els.cfgPassword.type = els.cfgPassword.type === "password" ? "text" : "password";
    });

    const runActiveFilters = () => {
      const activeRunnable = Array.from(state.accountFilters).filter((k) => RUNNABLE_STATUS_FILTERS.has(k));
      const hasSearch = Boolean(state.accountQuery.trim());
      if (!hasSearch && !state.accountFilters.has("batch") && activeRunnable.length > 0) {
        startRun(null, { statuses: activeRunnable });
        return;
      }
      const visibleRunnable = filteredAccountsList()
        .filter((a) => a.status !== "running")
        .map((a) => a.address);
      if (!visibleRunnable.length) {
        showToast("Không có tài khoản nào phù hợp để chạy.");
        return;
      }
      startRun(visibleRunnable);
    };

    els.startRunBtn.addEventListener("click", () => {
      if (state.data && state.data.running) {
        startRun(null);
      } else if (state.selectedEmails.size > 0) {
        startRun(Array.from(state.selectedEmails));
      } else if (state.accountFilters.size > 0) {
        runActiveFilters();
      } else {
        startRun(null);
      }
    });
    if (els.runFilteredStatusesBtn) {
      els.runFilteredStatusesBtn.addEventListener("click", runActiveFilters);
    }
    els.runSelectedBtn.addEventListener("click", () => {
      state.selectedEmails.clear();
      els.selectAllAccounts.checked = false;
      renderTopAndKpi();
      renderAccounts();
    });
    if (els.openSelectedAccountsBtn) {
      els.openSelectedAccountsBtn.addEventListener("click", () => {
        openAccounts(Array.from(state.selectedEmails));
      });
    }
    if (els.checkVideoSelectedBtn) {
      els.checkVideoSelectedBtn.addEventListener("click", () => {
        checkVideoAccounts(Array.from(state.selectedEmails));
      });
    }
    if (els.copySelectedEmailBtn) {
      els.copySelectedEmailBtn.addEventListener("click", () => {
        copyAccounts(Array.from(state.selectedEmails), "email");
      });
    }
    if (els.copySelectedFullBtn) {
      els.copySelectedFullBtn.addEventListener("click", () => {
        copyAccounts(Array.from(state.selectedEmails), "full");
      });
    }
    if (els.applyBulkStatusBtn && els.bulkStatusSelect) {
      els.applyBulkStatusBtn.addEventListener("click", () => {
        updateAccountsStatus(Array.from(state.selectedEmails), els.bulkStatusSelect.value);
      });
    }
    if (els.applyBulkNoteBtn && els.bulkNoteInput) {
      const submitBulkNote = () => {
        updateAccountsNote(Array.from(state.selectedEmails), els.bulkNoteInput.value);
      };
      els.applyBulkNoteBtn.addEventListener("click", submitBulkNote);
      els.bulkNoteInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          submitBulkNote();
        }
      });
    }
    if (els.clearSelectionBarBtn) {
      els.clearSelectionBarBtn.addEventListener("click", () => {
        state.selectedEmails.clear();
        els.selectAllAccounts.checked = false;
        renderTopAndKpi();
        renderAccounts();
      });
    }

    els.mainTabs.addEventListener("click", (e) => {
      const btn = e.target.closest(".tab-btn");
      if (!btn) return;
      state.activeTab = btn.dataset.tab;
      els.mainTabs.querySelectorAll(".tab-btn").forEach((b) => {
        const active = b.dataset.tab === state.activeTab;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", String(active));
      });
      els.panelAccounts.hidden = state.activeTab !== "accounts";
      els.panelRefs.hidden = state.activeTab !== "refs";
      els.panelLogs.hidden = state.activeTab !== "logs";
      els.panelInstances.hidden = state.activeTab !== "instances";
    });

    els.accountSearch.addEventListener("input", () => {
      state.accountQuery = els.accountSearch.value;
      renderAccounts();
    });

    els.accountFilters.addEventListener("click", (e) => {
      const pill = e.target.closest(".filter-pill");
      if (!pill) return;
      toggleAccountFilter(pill.dataset.filter || "all", { clearSelection: true });
    });

    els.selectAllAccounts.addEventListener("change", () => {
      const visible = filteredAccountsList();
      if (els.selectAllAccounts.checked) {
        state.selectedEmails.clear();
        visible.forEach((a) => state.selectedEmails.add(a.address));
      } else {
        visible.forEach((a) => state.selectedEmails.delete(a.address));
      }
      renderTopAndKpi();
      renderAccounts();
    });

    els.refAddForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        state.data = await api("/api/ref/add", {
          method: "POST",
          body: JSON.stringify({
            email: els.refEmailInput.value,
            code: els.refCodeInput.value,
          }),
        });
        els.refEmailInput.value = "";
        els.refCodeInput.value = "";
        renderAll();
        showToast("Đã thêm mã mời vào H:\\muse\\ref.txt");
      } catch (err) {
        showToast(err.message);
      }
    });

    els.copyAllDoneBtn.addEventListener("click", () => {
      const done = ((state.data && state.data.results) || []).filter((r) => r.status === "done");
      if (!done.length) {
        showToast("Chưa có tài khoản DONE nào.");
        return;
      }
      const text = done.map((r) => `${r.email}|${r.password}|${r.my_ref}`).join("\n");
      copyText(text, `Đã sao chép ${done.length} tài khoản DONE`);
    });

    els.drawerCloseBtn.addEventListener("click", closeDrawer);
    els.drawerBackdrop.addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (els.otpModal && !els.otpModal.hidden) closeOtpModal();
      else if (els.importMailModal && !els.importMailModal.hidden) closeImportMailModal();
      else if (els.exportFileModal && !els.exportFileModal.hidden) closeExportFileModal();
      else if (state.drawerEmail) closeDrawer();
    });
  }

  initPrivacy();
  initTheme();
  initMailMode();
  initEvents();
  refreshState();
})();
